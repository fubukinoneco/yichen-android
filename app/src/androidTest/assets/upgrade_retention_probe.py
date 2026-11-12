"""Test assets only: genuine old-APK seed, same-install new-APK reopen.

All imports below resolve from the target's Chaquopy payload. Only the external
HTTP model and its historical clock are fixtures; no current host runtime is
copied into the app. Private baselines contain synthetic data and are not output.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import re
import socket
import sys
import time


CONFIG = {"provider": "openai", "base_url": "https://upgrade-probe.invalid/v1",
    "model_id": "LABELLED-upgrade-model", "api_key": "LABELLED-synthetic-not-a-paid-key",
    "allow_nonlocal": True}
ACCOUNT = "labelled-upgrade-retention"
PASSWORD = "LABELLED synthetic upgrade password not a real account"
CHANNEL_KEY = "LABELLED-synthetic-retained-channel-credential-not-a-real-key"
SEQUENCE_CONTRACT = "enabled_output_0_1_69_to_0_1_70_v1"
SEQUENCE_ID = "test.android.retention.enabled_output"
SEQUENCE_AUTHOR_PROMPT = "LABELLED-upgrade-publish-output: publish the labelled inert OUTPUT fixture only."
SEQUENCE_NOTE = "LABELLED private user source: keep these exact bytes through APK replacement.\n"
ACTIVE_USE_CAPTURE = {"evidence_token": "711af16a-6a61-42a9-86da-f3022df51d96",
    "fixture_nonce": "10f71e865c2649558aaf061e32c1c633", "driver_schema_version": "phone-live-v1",
    "candidate_apk_sha256": "80d5cfecedcac2806fc84e2300942e2652f8f2b7b7ba0c59a2ad9a5690be2b77",
    "test_apk_sha256": "0b1f44adf52c99439b30f2bf6690c9677ff456fc0f036d39572f243406eb55a7",
    "avd_name": "Yichen_Upgrade_0169_0170_20261028",
    "readonly_sha256": "df00fb6e663f463c079d759d69274c64297f31596dbaa72fc94c27d9a3c9566a"}
ACTIVE_USE_CAPTURE_PATH = Path("/sdcard/Android/data/com.yichen.android/files/phone-operation-live") / ACTIVE_USE_CAPTURE["evidence_token"] / "report.json"
RETENTION_ROW_BUDGET = 1024
RETENTION_BYTE_BUDGET = 32 * 1024 * 1024
TEST_CHANNEL_ID = "android-149a40b4-4cf4-4ace-b9bc-42106edaf1a0"
TEST_CHANNEL_MANIFEST_SCHEMA = "upgrade-test-channel-v1"
TEST_CHANNEL_MANIFEST_PATH = Path("test-channels/volcengine/channel.json")
SELF_PID = "PID_00000000000000000000000000"
SELF_CHANNEL = ("system_internal", "module:beichen", "beichen:self")
SELF_KEY = "account_" + hashlib.sha256("\0".join(SELF_CHANNEL).encode()).hexdigest()[:32]
SELF_BINDINGS_TABLE = "relationship_account_bindings"
STABLE_TABLES = ("xingshi_schema_versions", "mobile_installation_root", "mobile_person_registry",
    "mobile_relationship_records", "mobile_account_bindings", "mobile_external_core_admins",
    "mobile_governance_state", "mobile_permission_groups", "mobile_external_core_credentials",
    "formal_runs", "formal_period_heads", "formal_source_bindings", "run_receipts",
    "commit_receipts", SELF_BINDINGS_TABLE, "social_organization_memberships")


def require(condition, code):
    if not condition:
        raise AssertionError("upgrade_probe." + code)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def sequence_contract(mode, install, baseline):
    """Retain the original code70 seed across explicitly reviewed release targets."""
    if mode == "seed":
        return SEQUENCE_CONTRACT if type(install.get("version_code")) is int and install["version_code"] == 70 else None
    require(mode == "verify" and isinstance(baseline, dict), "sequence_contract_mode")
    contract = baseline.get("sequence_contract")
    if baseline["install"].get("version_code") == 70:
        require(contract == SEQUENCE_CONTRACT and type(install.get("version_code")) is int
            and install["version_code"] in (71, 72, 76, 77, 78, 83), "sequence_contract_apk_pair")
    else:
        require(contract is None, "sequence_contract_unexpected")
    return contract


class PublishedOutputFixture:
    """Only model HTTP is scripted; all tool results and authority are original."""
    def __init__(self):
        self.step, self.candidate_id, self.freeze_ref, self.complete = 0, None, None, False

    @staticmethod
    def definition():
        from core.beichen_hub.contracts import AbilityProtocol, ProtocolNode, ProtocolNodeType
        return AbilityProtocol(protocol_id=SEQUENCE_ID, protocol_name="LABELLED enabled private OUTPUT",
            version="1.0.0", description="LABELLED synthetic private publication, no business effects",
            entry_node="out", nodes=[ProtocolNode(node_id="out", node_type=ProtocolNodeType.OUTPUT,
                title="LABELLED retained output", instruction="Return the supplied context without tools or models.")])

    def message(self, payload):
        require(not self.complete and self.step <= 9, "sequence_authoring_replay")
        if self.step:
            previous = [item for item in payload["messages"]
                if item.get("role") == "tool" and item.get("tool_call_id") == "LABELLED-sequence-" + str(self.step - 1)]
            require(len(previous) == 1, "sequence_authoring_result_missing")
            result = json.loads(previous[0]["content"])
            require(result.get("status") == "succeeded" and isinstance(result.get("output"), dict)
                and not result["output"].get("truncated"), "sequence_authoring_result_not_success")
            output = result["output"]
            if self.step == 3:
                require(isinstance(output.get("candidate_id"), str), "sequence_candidate_result")
                self.candidate_id = output["candidate_id"]
            elif self.step == 5:
                require(output.get("valid") is True and output.get("static_check") == "passed"
                    and output.get("candidate_id") == self.candidate_id
                    and isinstance(output.get("freeze_ref"), str), "sequence_static_result")
                self.freeze_ref = output["freeze_ref"]
            elif self.step == 7:
                require(output.get("candidate_id") == self.candidate_id and output.get("freeze_ref") == self.freeze_ref
                    and output.get("isolated_test") == "passed" and output.get("test_scope") == "installed_node_contracts",
                    "sequence_composition_result")
            elif self.step == 9:
                require(output.get("candidate_id") == self.candidate_id and output.get("protocol_id") == SEQUENCE_ID
                    and output.get("version") == "1.0.0" and output.get("publication_state") == "published"
                    and output.get("activation") == "active", "sequence_publication_result")
                self.complete = True
                return {"role": "assistant", "content": "LABELLED original private OUTPUT publication completed."}, "stop"
        if self.step == 0:
            name, arguments = "beichen_explore_package", {"package_id": "beichen.behavior.creation.sequence"}
        elif self.step in (1, 3, 5, 7):
            operation = {1: "save_candidate", 3: "validate_candidate", 5: "test_candidate", 7: "publish_candidate"}[self.step]
            name, arguments = "beichen_describe_capability", {"name": "sequence_authoring_" + operation, "target_kind": "tool"}
        elif self.step == 2:
            name, arguments = "sequence_authoring_save_candidate", {"definition": self.definition().model_dump(mode="json"),
                "files": [{"path": "notes/private-source.txt", "content": SEQUENCE_NOTE}]}
        elif self.step == 4:
            name, arguments = "sequence_authoring_validate_candidate", {"candidate_id": self.candidate_id}
        else:
            name = "sequence_authoring_" + ("test_candidate" if self.step == 6 else "publish_candidate")
            arguments = {"freeze_ref": self.freeze_ref}
        require(name in {item["function"]["name"] for item in payload.get("tools", ())}, "sequence_tool_not_disclosed")
        message = {"role": "assistant", "content": None, "tool_calls": [{"id": "LABELLED-sequence-" + str(self.step),
            "type": "function", "function": {"name": name, "arguments": encoded(arguments)}}]}
        self.step += 1
        return message, "tool_calls"


def seed_enabled_sequence(owner, fixture):
    from mobile_sequence_sandbox import MobileSequenceSandboxOwner

    class ForbiddenNativeExecution:
        """Pure OUTPUT composition must never enter the native SCRIPT runner."""
        calls = 0

        def execute(self, *args, **kwargs):
            self.calls += 1
            raise AssertionError("upgrade_probe.sequence_native_execution_forbidden")

        cancel = execute

    provider = owner.app.mobile_sequence_authoring
    require(provider.sandbox_owner is None and provider.activation_owner is owner.app.sequence_activation_owner,
        "sequence_original_publication_owner")
    native = ForbiddenNativeExecution()
    sandbox = MobileSequenceSandboxOwner(owner.formal_host, native)
    original = provider.sandbox_owner
    try:
        provider.sandbox_owner = sandbox
        run_id = conversation(owner, SEQUENCE_AUTHOR_PROMPT, "LABELLED-sequence-authoring")
        require(fixture.complete and fixture.candidate_id is not None and native.calls == 0,
            "sequence_publication_incomplete")
        # Read original durable executions, not model claims about publication.
        repository = owner.app.runtime_state.tool_executions
        requests = [repository._decode_request(row) for row in repository._database.read_all(
            "SELECT * FROM tool_executions WHERE run_id=?", (run_id,))]
        for step, operation in ((2, "save_candidate"), (4, "validate_candidate"), (6, "test_candidate"), (8, "publish_candidate")):
            # Provider wire IDs and the original Runner's durable tool IDs differ.
            matches = [item for item in requests if item.provider_call_id == "LABELLED-sequence-" + str(step)]
            require(len(matches) == 1 and matches[0].run_id == run_id
                and matches[0].capability_id == "beichen.sequence.authoring." + operation
                and matches[0].llm_name == "sequence_authoring_" + operation,
                "sequence_original_request_binding_" + operation)
            request = matches[0]
            result = repository.lookup(request)
            require(result is not None and result.status.value == "succeeded"
                and result.run_id == request.run_id and result.invocation_id == request.invocation_id
                and result.execution_id == request.execution_id and result.tool_call_id == request.tool_call_id
                and result.provider_call_id == request.provider_call_id and result.capability_id == request.capability_id,
                "sequence_original_execution_missing_" + operation)
        old_pins = []
        from core.beichen_hub.contracts import sequence_canonical_hash
        from mobile_phone_guidance import PHONE_GUIDE_ID
        from mobile_sequence_guidance import SEQUENCE_GUIDE_ID
        for protocol_id in (PHONE_GUIDE_ID, SEQUENCE_GUIDE_ID):
            value = owner.app.sequence_protocols.get(protocol_id)
            old_pins.append({"protocol_id": protocol_id, "version": value.version,
                "definition_hash": sequence_canonical_hash(value.model_dump(mode="json")),
                "definition": value.model_dump(mode="json")})
        return {"contract": SEQUENCE_CONTRACT, "candidate_id": fixture.candidate_id, "run_id": run_id,
            "protocol_id": SEQUENCE_ID, "version": "1.0.0", "old_framework_pins": old_pins}
    finally:
        provider.sandbox_owner = original
        sandbox.stop()


def enabled_sequence_snapshot(owner, retained):
    from core.beichen_hub.contracts import sequence_canonical_hash
    provider, activation = owner.app.mobile_sequence_authoring, owner.app.sequence_activation_owner
    require(retained.get("contract") == SEQUENCE_CONTRACT and retained.get("protocol_id") == SEQUENCE_ID
        and retained.get("version") == "1.0.0", "sequence_descriptor_invalid")
    directory, protocol, package, _ = provider._candidate(retained["candidate_id"])
    require(protocol == PublishedOutputFixture.definition(), "sequence_definition_changed")
    definition = protocol.model_dump(mode="json")
    pin = (protocol.protocol_id, protocol.version, sequence_canonical_hash(definition))
    require(owner.app.sequence_protocols.get(protocol.protocol_id) == protocol
        and [item for item in owner.app.sequence_protocols.list_protocols() if item.protocol_id == protocol.protocol_id] == [protocol]
        and activation.store.protocols.get(pin) == protocol, "sequence_not_discoverable_or_exact_pin_missing")
    lifecycle = activation.lifecycle(protocol_id=protocol.protocol_id)["items"]
    require(len(lifecycle) == 1 and lifecycle[0]["state"] == "enabled" and lifecycle[0]["registered"] is True
        and lifecycle[0]["definition_available"] is True and lifecycle[0]["manageable"] is True,
        "sequence_private_not_enabled")
    records = {}
    with provider._database() as db:
        for table in ("sequence_authoring_publications", "sequence_activation_heads", "sequence_activation_owner_bindings"):
            records[table] = [dict(row) for row in db.execute("SELECT * FROM " + table + " WHERE protocol_id=? ORDER BY rowid",
                (protocol.protocol_id,))]
        records["sequence_authoring_operations"] = [dict(row) for row in db.execute(
            "SELECT * FROM sequence_authoring_operations ORDER BY rowid")
            if json.loads(row["approval_json"]).get("run_id") == retained["run_id"]]
    publications = records["sequence_authoring_publications"]
    require(len(publications) == 1 and publications[0]["candidate_id"] == retained["candidate_id"]
        and publications[0]["package_hash"] == package.package_hash and publications[0]["status"] == "completed",
        "sequence_durable_publication_missing")
    sandbox = json.loads(publications[0]["sandbox_receipt_json"])
    require(sandbox.get("checker") == "android_installed_composition_preflight_v1"
        and sandbox.get("test_scope") == "installed_node_contracts" and sandbox.get("business_execution") == "not_run"
        and sandbox.get("status") == "passed" and sandbox.get("subject_package_hash") == package.package_hash,
        "sequence_real_composition_receipt_missing")
    operations = records["sequence_authoring_operations"]
    require([row["operation"] for row in operations] == ["save_candidate", "test_candidate", "publish_candidate"]
        and all(row["status"] == "completed" and json.loads(row["approval_json"]).get("authority") == "authenticated_beichen_run"
            and json.loads(row["approval_json"]).get("confirmation_grant") is None for row in operations)
        and operations[-1]["execution_id"] == publications[0]["execution_id"], "sequence_original_authority_missing")
    old_pins = retained["old_framework_pins"]
    from mobile_phone_guidance import PHONE_GUIDE_ID
    from mobile_sequence_guidance import SEQUENCE_GUIDE_ID
    require(len(old_pins) == 2 and {item["protocol_id"] for item in old_pins} == {PHONE_GUIDE_ID, SEQUENCE_GUIDE_ID},
        "sequence_old_framework_pins_missing")
    for item in old_pins:
        key = (item["protocol_id"], item["version"], item["definition_hash"])
        require(sequence_canonical_hash(item["definition"]) == key[2]
            and item["definition"].get("protocol_id") == key[0]
            and item["definition"].get("version") == key[1], "sequence_old_framework_pin_not_resolved")
        # These seed records are audit material, not a request to keep old builtins callable.
        # The code72 policy upgrades current private references; its inventory is checked separately.
        current = owner.app.sequence_protocols.get(item["protocol_id"])
        if current.version == item["version"]:
            original = activation.store.protocols.get(key)
            require(original is not None and original.model_dump(mode="json") == item["definition"],
                "sequence_old_framework_pin_not_resolved")
    material = {path.relative_to(directory).as_posix(): path.read_bytes().hex()
        for path in sorted(directory.rglob("*")) if path.is_file()}
    require(material.get("notes/private-source.txt") == SEQUENCE_NOTE.encode().hex()
        and "published_manifest.json" in material, "sequence_private_material_missing")
    return {"definition": definition, "definition_hash": pin[2], "package_hash": package.package_hash,
        "material": material, "records": records, "lifecycle": lifecycle, "old_framework_pins": old_pins}


def verify_enabled_sequence_upgrade(owner, retained, before, *, evidence, target_version_code=72):
    current = enabled_sequence_snapshot(owner, retained)
    require(current == before, "retention_mismatch_enabled_private_sequence")
    require(all(type(evidence.get(key)) is int and evidence[key] == 0
        for key in ("mock_model_requests", "blocked_network_attempts")), "sequence_upgrade_replayed")
    restored = owner.app.sequence_activation_owner.restoration_component.result
    require(restored is not None and restored["rejected"] == [] and restored["resumed_tasks"] is False
        and restored["restored_grants"] is False and {"protocol_id": SEQUENCE_ID, "version": "1.0.0"} in restored["restored"],
        "sequence_original_restoration_missing")
    from mobile_phone_guidance import PHONE_GUIDE_ID
    from mobile_sequence_guidance import SEQUENCE_GUIDE_ID
    require(type(target_version_code) is int and target_version_code in (71, 72, 76, 77, 78, 83),
        "sequence_contract_apk_pair")
    expected = {PHONE_GUIDE_ID: "2.1.0", SEQUENCE_GUIDE_ID: "1.0.13" if target_version_code in (76, 77, 78, 83) else "1.0.12"}
    require({key: owner.app.sequence_protocols.get(key).version for key in expected} == expected,
        "sequence_current_builtins_not_upgraded")
    return current


def private_phone_dependency_audit(owner, *, evidence):
    """Check archived publication evidence and, when available, current migrated heads."""
    import sqlite3
    from contextlib import closing
    from core.beichen_hub.contracts import ProtocolNodeType, sequence_canonical_hash
    from mobile_phone_guidance import PHONE_GUIDE_ID

    require(all(type(evidence.get(key)) is int and evidence[key] == 0
        for key in ("mock_model_requests", "blocked_network_attempts")), "phone_dependency_audit_model_or_network")
    app = owner.app
    provider, store = app.mobile_sequence_authoring, app.sequence_activation_owner.store
    before = digest({"protocols": sorted((key, value.model_dump(mode="json")) for key, value in store.protocols.items()),
                     "extra_specs": sorted((key, value) for key, value in store.extra_specs.items())})
    path = app.project_root / "runtime_state" / "beichen_hub" / "sequence_authoring.sqlite3"
    owned = True
    for parent in path.parents:
        if parent == app.project_root:
            break
        owned = owned and not parent.is_symlink()
    require(path.is_file() and not path.is_symlink() and owned, "phone_dependency_audit_store_missing_or_unowned")
    references, scanned = [], 0
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        publications = db.execute("SELECT protocol_id,version,candidate_id,package_hash FROM sequence_authoring_publications "
            "WHERE status='completed' ORDER BY protocol_id,version").fetchall()
        bindings_exist = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sequence_activation_owner_bindings'").fetchone() is not None
        for row in publications:
            _, protocol, package, _ = provider._candidate(row["candidate_id"])
            require(protocol.protocol_id == row["protocol_id"] and protocol.version == row["version"]
                and package.package_hash == row["package_hash"], "phone_dependency_audit_publication_changed")
            nodes = [node for node in protocol.nodes if node.node_type == ProtocolNodeType.PROTOCOL]
            binding = db.execute("SELECT package_hash,bindings_json FROM sequence_activation_owner_bindings "
                "WHERE protocol_id=? AND version=?", (protocol.protocol_id, protocol.version)).fetchone() if bindings_exist else None
            require(not nodes or binding is not None and binding["package_hash"] == package.package_hash,
                "phone_dependency_audit_frozen_bindings_missing")
            specs = {} if binding is None else json.loads(binding["bindings_json"])
            require(isinstance(specs, dict), "phone_dependency_audit_frozen_bindings_invalid")
            scanned += 1
            for node in nodes:
                spec = specs.get(node.node_id)
                declared = node.metadata.get("android_protocol_binding_v1", {})
                require(isinstance(spec, dict) and spec.get("protocol_id") == declared.get("protocol_id")
                    and spec.get("version") == declared.get("version"), "phone_dependency_audit_binding_changed")
                if spec["protocol_id"] != PHONE_GUIDE_ID:
                    continue
                pin = (spec["protocol_id"], spec["version"], spec.get("definition_hash"))
                resolved = store.protocols.get(pin)
                exact = (resolved is not None and sequence_canonical_hash(resolved.model_dump(mode="json")) == pin[2]
                         and (spec.get("package_hash") is None or store.package_hashes.get(pin) == spec["package_hash"]))
                references.append({"parent_protocol_id": protocol.protocol_id, "parent_version": protocol.version,
                    "node_id": node.node_id, "protocol_id": pin[0], "version": pin[1], "definition_hash": pin[2],
                    "exact_resolved": exact})
        require(db.total_changes == 0, "phone_dependency_audit_database_written")
    inventory_reader = getattr(app.sequence_activation_owner, "current_builtin_reference_inventory", None)
    current_inventory = inventory_reader() if callable(inventory_reader) else None
    after = digest({"protocols": sorted((key, value.model_dump(mode="json")) for key, value in store.protocols.items()),
                    "extra_specs": sorted((key, value) for key, value in store.extra_specs.items())})
    require(before == after, "phone_dependency_audit_runtime_mutated")
    return {"contract": "installed_private_phone_dependencies_readonly_v1", "scope": "all_completed_private_publications",
        "passed": all(item["exact_resolved"] for item in references)
            and (current_inventory is None or current_inventory.get("passed") is True), "inventory_complete": True,
        "current_builtin_references": current_inventory,
        "archived_pin_resolution_is_not_runtime_admission": True,
        "published_private_graphs_scanned": scanned, "phone_dependencies_checked": len(references),
        "unpublished_2_0_0_dependencies_checked": sum(item["version"] == "2.0.0" for item in references),
        "unresolved_count": sum(not item["exact_resolved"] for item in references), "pins": references,
        "read_only": True, "database_open_mode": "ro", "database_changes": 0, "runtime_state_unchanged": True,
        "model_requests": 0, "native_transactions_performed": 0, "historical_definitions_rebound": False}


def retained_run_projection(record, responses, *, include_native_closure=False):
    """Project one already-read RunRecord; seed's historical shape stays exact."""
    value = {"state": record.state.model_dump(mode="json"), "root_event": record.root_event.model_dump(mode="json"),
        "responses": responses}
    if include_native_closure:
        from core.beichen_hub.run_repository import is_native_default_run
        value["native_response_closure"] = {
            "source": "same_readonly_run_record_v1", "run_id": str(record.state.run_id),
            "root_event_sha256": digest(value["root_event"]), "native_default_run": is_native_default_run(record),
            "native_response_closed_reason": record.native_response_closed_reason,
            "terminal_response_intent": (record.terminal_response_intent.model_dump(mode="json")
                if record.terminal_response_intent is not None else None),
            "execution_lease_id": record.execution_lease_id, "execution_generation": record.execution_generation}
    return value


def load_passed_timeout_anchors(directory, baseline, install):
    """Use preserved successful verify reports in this nonce directory, not a guessed hash."""
    from core.beichen_hub.contracts import response_id_for_emission
    paths = sorted(Path(directory).glob("report-verify-*.json"))
    require(len(paths) <= 64, "retained_anchor_report_budget")
    anchors = {}
    for path in paths:
        require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 512 * 1024,
            "retained_anchor_report_file")
        raw = path.read_bytes()
        value = json.loads(raw)
        if value.get("passed") is not True or value.get("mode") != "verify" or value.get("stage") != "complete":
            continue
        require(path.name == "report-verify-" + str(value.get("attempt_id")) + ".json"
            and re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}", str(value.get("attempt_id"))),
            "retained_anchor_attempt_binding")
        if not all(value.get("target_install", {}).get(key) == install[key]
                for key in ("uid", "files_dir", "signing_sha256")):
            continue
        require(value.get("identity_stable_ids_sha256") == digest(baseline["identity"])
            and value.get("no_model_replay_verified") is True
            and all(type(value.get("evidence", {}).get(key)) is int and value["evidence"][key] == 0
                for key in ("mock_model_requests", "blocked_network_attempts")), "retained_anchor_pass_proof")
        if value.get("natural_expiry_verified") is False:
            require(value.get("natural_expiry_evidence") == [], "retained_anchor_nonexpiry_proof")
            continue
        require(value.get("natural_expiry_verified") is True, "retained_anchor_pass_proof")
        for item in value.get("natural_expiry_evidence", []):
            run_id = item.get("run_id")
            if run_id not in baseline["snapshot"]["runs"]:
                continue
            original = baseline["snapshot"]["runs"][run_id]
            pending = original["state"].get("pending_interaction")
            if original["state"]["status"] != "waiting_for_input" or not isinstance(pending, dict):
                continue
            if item.get("after_revision") != original["state"]["revision"] + 1:
                continue
            emission = "terminal:interaction_expired:" + pending["interaction_id"]
            require(item.get("root_event_sha256") == digest(original["root_event"])
                and item.get("before_revision") == original["state"]["revision"]
                and item.get("after_revision") == original["state"]["revision"] + 1
                and item.get("unfinished_state") == "timed_out" and item.get("timeout_emission_key") == emission
                and item.get("added_timeout_response_id") == str(response_id_for_emission(run_id, emission))
                and re.fullmatch(r"[a-f0-9]{64}", str(item.get("added_timeout_response_sha256"))), "retained_anchor_timeout_binding")
            anchor = {"source": "preserved_passed_verify_report_v1", "run_id": run_id,
                "report_file": path.name, "report_sha256": hashlib.sha256(raw).hexdigest(),
                "root_event_sha256": item["root_event_sha256"], "expiry_revision": item["after_revision"],
                "finished_at": item["finished_at"], "checked_at": item["checked_at"],
                "response_id": item["added_timeout_response_id"], "response_sha256": item["added_timeout_response_sha256"],
                "emission_key": emission}
            previous = anchors.get(run_id)
            require(previous is None or all(previous[key] == anchor[key] for key in (
                "root_event_sha256", "expiry_revision", "finished_at", "response_id", "response_sha256", "emission_key")),
                "retained_anchor_conflict")
            anchors.setdefault(run_id, anchor)
    return anchors


def cold_start_run_diagnostics(owner, host, before, after, *, evidence):
    """Fixed retained Runs only, original scope-bound audit reader and query-only SQL."""
    import sqlite3
    from contextlib import closing
    from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
    from mobile_cold_start import read_cold_start_runtime_record
    require(all(type(evidence.get(key)) is int and evidence[key] == 0
        for key in ("mock_model_requests", "blocked_network_attempts")), "retained_run_replay_or_network")
    require(len(before) <= 8, "retained_audit_run_budget")
    repository = owner.app.runtime_state.run_repository
    require(type(repository) is SQLiteRunRepository and owner.app.runtime._repository is repository,
        "retained_audit_original_repository")
    path = repository._database.path.resolve()
    require(path.is_file() and not path.is_symlink() and path.is_relative_to(owner.root.resolve()), "retained_audit_database_path")
    filename = str(path)
    if filename.startswith("\\\\?\\"):
        filename = filename[4:]
    result = {}
    with host.identity.authenticated_operation(), closing(sqlite3.connect(Path(filename).as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        for run_id in sorted(before):
            entry = {"source": "original_query_only_cold_start_audit_v1", "run_id": run_id,
                "workspace_id": host.scope.workspace_id, "database_open_mode": "ro", "query_only": True,
                "database_changes": 0, "validation_complete": False, "audit_present": False,
                "repository_type": type(repository).__module__ + "." + type(repository).__qualname__}
            result[run_id] = entry
            try:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='mobile_cold_start_abandoned_runs'").fetchone()
                row = None if exists is None else db.execute("SELECT * FROM mobile_cold_start_abandoned_runs "
                    "WHERE workspace_id=? AND run_id=?", (host.scope.workspace_id, run_id)).fetchone()
                if row is None:
                    entry["reader_receipt"] = read_cold_start_runtime_record(owner.root, host, db, run_id)
                    require(entry["reader_receipt"] is None, "retained_cold_audit_missing")
                    entry["validation_complete"] = True
                    continue
                entry["audit_present"] = True
                entry["audit"] = dict(row)
                saved = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
                record = repository._decode_record(saved)
                entry["record_state_sha256"] = digest(record.state.model_dump(mode="json"))
                entry["root_event_sha256"] = digest(record.root_event.model_dump(mode="json"))
                entry["record_matches_capture"] = (entry["record_state_sha256"] == digest(after[run_id]["state"])
                    and entry["root_event_sha256"] == digest(after[run_id]["root_event"])
                    and retained_run_projection(record, [], include_native_closure=True)["native_response_closure"]
                        == after[run_id].get("native_response_closure"))
                rows = db.execute("SELECT * FROM response_outbox WHERE run_id=? ORDER BY sequence LIMIT 65", (run_id,)).fetchall()
                require(len(rows) <= 64, "retained_cold_response_budget")
                fields = ("response_id", "run_id", "sequence", "emission_key", "adapter", "instance_id", "status",
                    "publication_started_at", "last_error_code", "consumer_id", "lease_id", "lease_expires_at", "updated_at")
                entry["outbox"] = [{**{key: row[key] for key in fields}, "response_sha256": digest(
                    owner.app.runtime_state.response_outbox._decode_response(row).model_dump(mode="json"))} for row in rows]
                discarded = db.execute("SELECT * FROM mobile_cold_start_discarded_responses "
                    "WHERE workspace_id=? AND run_id=? ORDER BY response_id LIMIT 65", (host.scope.workspace_id, run_id)).fetchall()
                require(len(discarded) <= 64, "retained_cold_response_budget")
                entry["discarded_responses"] = [dict(row) for row in discarded]
                entry["reader_receipt"] = read_cold_start_runtime_record(owner.root, host, db, run_id)
                require(entry["reader_receipt"] is not None, "retained_cold_audit_missing")
                require(db.total_changes == 0, "retained_cold_database_written")
                entry["validation_complete"] = True
            except Exception as error:
                message = str(error)
                entry["error_code"] = (getattr(error, "code", None) or
                    (message if message.startswith("upgrade_probe.") and len(message) < 200 else "upgrade_probe.retained_audit_unavailable"))
                entry["error_type"] = type(error).__name__
        require(db.total_changes == 0, "retained_cold_database_written")
    return result


def verify_cold_start_expiry(run_id, previous, current, root, closure, audit, anchor, checked_at):
    from mobile_cold_start import ABANDONED_REASON
    require(isinstance(audit, dict) and audit.get("source") == "original_query_only_cold_start_audit_v1"
        and audit.get("run_id") == run_id and audit.get("database_open_mode") == "ro" and audit.get("query_only") is True
        and type(audit.get("database_changes")) is int and audit["database_changes"] == 0
        and audit.get("validation_complete") is True and audit.get("audit_present") is True
        and audit.get("record_matches_capture") is True and audit.get("record_state_sha256") == digest(current.model_dump(mode="json"))
        and audit.get("root_event_sha256") == digest(root.model_dump(mode="json")), "retained_cold_audit_unverified")
    row, reader = audit.get("audit"), audit.get("reader_receipt")
    scope = root.source.metadata.get("beichen_trusted_host_scope", {})
    require(isinstance(row, dict) and isinstance(reader, dict) and reader.get("verified") is True
        and row.get("workspace_id") == audit.get("workspace_id") == scope.get("workspace_id")
        and row.get("run_id") == reader.get("run_id") == run_id and reader.get("workspace_id") == row["workspace_id"]
        and row.get("original_status") == reader.get("original_status") == reader.get("current_status") == "timed_out"
        and row.get("original_failure_code") == reader.get("original_failure_code") == previous.failure_code == current.failure_code
        and row.get("reason_code") == reader.get("reason_code") == ABANDONED_REASON
        and type(row.get("unknown_effects")) is int and row["unknown_effects"] == 1 and reader.get("unknown_effects") is True
        and type(row.get("finalized")) is int and row["finalized"] == 1
        and re.fullmatch(r"android-cold-[a-f0-9]{32}", str(row.get("process_ref")))
        and reader.get("agent_tasks") == [] and reader.get("tool_executions") == [], "retained_cold_audit_binding")
    require(isinstance(closure, dict) and closure["native_default_run"] is True
        and closure["native_response_closed_reason"] is None and closure["terminal_response_intent"] is None
        and closure["execution_lease_id"] is None and closure["execution_generation"] is None,
        "retained_cold_record_not_settled")
    try:
        abandoned = datetime.fromisoformat(row["abandoned_at"])
        anchored_finish = datetime.fromisoformat(anchor["finished_at"])
        anchored_check = datetime.fromisoformat(anchor["checked_at"])
    except (KeyError, TypeError, ValueError):
        require(False, "retained_cold_anchor_or_time_missing")
    require(current.finished_at is not None and abandoned.tzinfo is not None and anchored_check.tzinfo is not None
        and previous.pending_interaction.expires_at <= current.finished_at == anchored_finish
        and current.finished_at <= anchored_check <= abandoned <= current.updated_at <= checked_at
        and current.revision == previous.revision + 2, "retained_cold_deadline_or_revision")
    require(isinstance(anchor, dict) and anchor.get("source") == "preserved_passed_verify_report_v1"
        and anchor.get("run_id") == run_id and anchor.get("root_event_sha256") == digest(root.model_dump(mode="json"))
        and anchor.get("expiry_revision") == previous.revision + 1
        and re.fullmatch(r"[a-f0-9]{64}", str(anchor.get("report_sha256"))), "retained_cold_anchor_binding")
    return {"run_id": run_id, "workspace_id": row["workspace_id"], "process_ref": row["process_ref"],
        "reason_code": ABANDONED_REASON, "unknown_effects": True, "original_status": "timed_out",
        "abandoned_at": row["abandoned_at"], "expiry_revision": previous.revision + 1,
        "after_revision": current.revision, "extra_intent_clear_revision_count": 1,
        "anchor_report_file": anchor.get("report_file"), "anchor_report_sha256": anchor["report_sha256"],
        "audit_sha256": digest(audit), "effects_absent_claimed": False}


def verify_discarded_timeout(run_id, old_responses, new_responses, timeout, emission, audit, anchor):
    from mobile_cold_start import ABANDONED_REASON
    require(anchor.get("response_id") == str(timeout.response_id) and anchor.get("emission_key") == emission
        and anchor.get("response_sha256") == digest(new_responses[-1]), "retained_cold_timeout_anchor_changed")
    outbox, discarded, reader = audit.get("outbox"), audit.get("discarded_responses"), audit["reader_receipt"]
    require(isinstance(outbox, list) and isinstance(discarded, list) and 0 < len(outbox) <= 64 and 0 < len(discarded) <= 64,
        "retained_cold_response_audit_missing")
    expected = {item["response_id"]: item for item in new_responses}
    actual = {item["response_id"]: item for item in outbox}
    require(len(actual) == len(outbox) and set(actual) == set(expected), "retained_cold_outbox_binding")
    for identifier, item in actual.items():
        require(item["run_id"] == run_id and item["sequence"] == expected[identifier]["sequence"]
            and item["response_sha256"] == digest(expected[identifier])
            and item["adapter"] == "native_frontend" and item["instance_id"] == "native-default"
            and item["status"] in {"delivered", "dead_letter", "publication_uncertain"},
            "retained_cold_outbox_binding")
    ids = {item["response_id"] for item in discarded}
    require(len(ids) == len(discarded) and str(timeout.response_id) in ids and ids <= set(expected)
        and {(item["response_id"], item["status"]) for item in reader["responses"]}
            == {(item["response_id"], item["discarded_status"]) for item in discarded}, "retained_cold_discard_set")
    for item in discarded:
        current = actual[item["response_id"]]
        target = "dead_letter" if current["publication_started_at"] is None else "publication_uncertain"
        require(item["workspace_id"] == audit["workspace_id"] and item["run_id"] == run_id
            and item["original_status"] in {"pending", "leased"}
            and item["discarded_status"] == current["status"] == target
            and item["reason_code"] == current["last_error_code"] == ABANDONED_REASON
            and item["abandoned_at"] == current["updated_at"] == audit["audit"]["abandoned_at"]
            and all(current[key] is None for key in ("consumer_id", "lease_id", "lease_expires_at")), "retained_cold_discard_binding")
        if current["publication_started_at"] is not None:
            try:
                published = datetime.fromisoformat(current["publication_started_at"])
                abandoned_at = datetime.fromisoformat(item["abandoned_at"])
                require(published.tzinfo is not None and published <= abandoned_at, "retained_cold_publication_time")
            except (TypeError, ValueError):
                require(False, "retained_cold_publication_time")
    require(actual[str(timeout.response_id)]["emission_key"] == emission, "retained_cold_timeout_emission_changed")
    return [{"response_id": item["response_id"], "discarded_status": item["discarded_status"],
        "original_status": item["original_status"], "publication_started_at": actual[item["response_id"]]["publication_started_at"],
        "response_sha256": actual[item["response_id"]]["response_sha256"], "uncertainty_retained": item["discarded_status"] == "publication_uncertain"}
        for item in discarded]


def compare_retained_runs(before, after, *, evidence, observed_at=None, cold_start_audits=None, timeout_anchors=None):
    """Prove exact expiry, then one separately evidenced native close or cold discard."""
    from core.beichen_hub.contracts import (HubResponse, HubResponseKind, HubRunState,
        HubRunStatus, InboundEvent, ResponseErrorItem, ResponseInputRequestItem, response_id_for_emission)
    from core.beichen_hub.errors import HUB_INTERACTION_EXPIRED
    from core.beichen_hub.contracts.run import TERMINAL_STATUSES
    from core.beichen_hub.run_repository import NATIVE_RESPONSE_CLOSURE_REASONS
    require(isinstance(before, dict) and isinstance(after, dict) and set(before) == set(after), "retained_run_ids_changed")
    require(all(type(evidence.get(key)) is int and evidence[key] == 0
        for key in ("mock_model_requests", "blocked_network_attempts")), "retained_run_replay_or_network")
    checked_at = observed_at or datetime.now(timezone.utc)
    require(isinstance(checked_at, datetime) and checked_at.tzinfo is not None, "retained_run_observation_time")
    expired, unchanged, closures, abandoned = [], [], [], []
    cold_start_audits, timeout_anchors = cold_start_audits or {}, timeout_anchors or {}
    closure_projection_added = False
    retained_fields = {"state", "root_event", "responses"}
    closure_fields = {"source", "run_id", "root_event_sha256", "native_default_run", "native_response_closed_reason",
        "terminal_response_intent", "execution_lease_id", "execution_generation"}
    mutable = {"status", "revision", "pending_interaction", "updated_at", "finished_at"}
    for run_id in sorted(before):
        old, new = before[run_id], after[run_id]
        require(isinstance(old, dict) and isinstance(new, dict)
            and set(old) == retained_fields and set(new) in (retained_fields, retained_fields | {"native_response_closure"}),
            "retained_run_shape_changed")
        require(encoded(old["root_event"]) == encoded(new["root_event"]), "retained_root_event_changed")
        closure = new.get("native_response_closure")
        if "native_response_closure" in new:
            closure_projection_added = True
            native_root = InboundEvent.model_validate(new["root_event"])
            target = native_root.reply_target
            native_default = (native_root.source.adapter == "native_frontend"
                and native_root.source.instance_id == "native-default" and target is not None
                and target.adapter == "native_frontend" and target.instance_id == "native-default")
            require(isinstance(closure, dict) and set(closure) == closure_fields
                and closure["source"] == "same_readonly_run_record_v1" and closure["run_id"] == run_id
                and closure["root_event_sha256"] == digest(new["root_event"])
                and type(closure["native_default_run"]) is bool and closure["native_default_run"] == native_default
                and (closure["native_response_closed_reason"] is None
                    or closure["native_response_closed_reason"] in NATIVE_RESPONSE_CLOSURE_REASONS),
                "retained_native_closure_projection_binding")
            if closure["native_response_closed_reason"] is not None:
                require(native_default and new["state"].get("status") in {item.value for item in TERMINAL_STATUSES}
                    and closure["terminal_response_intent"] is None and closure["execution_lease_id"] is None
                    and closure["execution_generation"] is None, "retained_native_closure_not_settled")
        if encoded(old) == encoded({key: new[key] for key in retained_fields}):
            unchanged.append(run_id)
            continue
        previous = HubRunState.model_validate(old["state"])
        current = HubRunState.model_validate(new["state"])
        root = InboundEvent.model_validate(old["root_event"])
        pending = previous.pending_interaction
        require(previous.run_id == current.run_id == run_id and root.event_id == previous.inbound_event_id,
            "retained_run_binding_changed")
        require(previous.status == HubRunStatus.WAITING_FOR_INPUT and pending is not None
            and pending.kind.value == "input" and pending.expires_at is not None
            and current.status == HubRunStatus.TIMED_OUT and current.pending_interaction is None,
            "retained_run_not_natural_input_expiry")
        closed = closure is not None and closure["native_response_closed_reason"] is not None
        cold = (not closed and not (current.finished_at is not None and current.updated_at == current.finished_at
            and current.revision == previous.revision + 1) and run_id in cold_start_audits)
        cold_evidence = None
        if closed:
            require(current.finished_at is not None
                and pending.expires_at <= current.finished_at <= current.updated_at <= checked_at
                and current.revision == previous.revision + 2, "retained_native_closure_deadline_or_revision")
        elif cold:
            cold_evidence = verify_cold_start_expiry(run_id, previous, current, root, closure,
                cold_start_audits[run_id], timeout_anchors.get(run_id), checked_at)
        else:
            require(current.finished_at is not None and pending.expires_at <= current.finished_at <= checked_at
                and current.updated_at == current.finished_at and current.revision == previous.revision + 1,
                "retained_run_expiry_deadline_or_revision")
        changed = {key for key in set(old["state"]) | set(new["state"])
            if encoded(old["state"].get(key)) != encoded(new["state"].get(key))}
        require(set(old["state"]) == set(new["state"]) and changed == mutable,
            "retained_run_extra_state_change")
        expected_state = previous.transition(HubRunStatus.TIMED_OUT, now=current.finished_at)
        expiry_revision = expected_state.revision
        if closed or cold:
            expected_state = expected_state.model_copy(update={"revision": expiry_revision + 1, "updated_at": current.updated_at})
        require(encoded(new["state"]) == encoded(expected_state.model_dump(mode="json")), "retained_run_transition_changed")
        old_responses, new_responses = old["responses"], new["responses"]
        require(isinstance(old_responses, list) and isinstance(new_responses, list)
            and bool(old_responses) and len(new_responses) == len(old_responses) + 1
            and encoded(new_responses[:-1]) == encoded(old_responses), "retained_old_responses_changed")
        retained = [HubResponse.model_validate(value) for value in old_responses]
        require(len({value.response_id for value in retained}) == len(retained)
            and all(value.run_id == run_id and value.inbound_event_id == root.event_id for value in retained)
            and [value.sequence for value in retained] == sorted({value.sequence for value in retained}),
            "retained_old_response_binding")
        input_item = ResponseInputRequestItem(interaction_id=pending.interaction_id, prompt=pending.prompt,
            expected_format=pending.expected_format, expires_at=pending.expires_at, metadata=pending.metadata)
        require(sum(value.kind == HubResponseKind.INTERACTION and len(value.items) == 1
            and value.items[0] == input_item for value in retained) == 1, "retained_pending_response_missing")
        timeout = HubResponse.model_validate(new_responses[-1])
        require(current.finished_at <= timeout.created_at <= checked_at, "retained_timeout_response_time")
        emission = "terminal:interaction_expired:" + str(pending.interaction_id)
        expected = HubResponse(response_id=response_id_for_emission(run_id, emission), run_id=run_id,
            inbound_event_id=root.event_id, sequence=retained[-1].sequence + 1, kind=HubResponseKind.ERROR,
            reply_target=root.reply_target, created_at=timeout.created_at, metadata={"reason": "interaction_expired"},
            items=[ResponseErrorItem(code=HUB_INTERACTION_EXPIRED,
                message="The pending interaction expired before a response was received.", retryable=False,
                details={"interaction_id": pending.interaction_id})])
        require(timeout.response_id not in {value.response_id for value in retained}
            and encoded(new_responses[-1]) == encoded(expected.model_dump(mode="json")), "retained_timeout_response_changed")
        if cold:
            cold_evidence["discarded_responses"] = verify_discarded_timeout(run_id, old_responses, new_responses,
                timeout, emission, cold_start_audits[run_id], timeout_anchors[run_id])
            abandoned.append(cold_evidence)
        if closed:
            closures.append({"run_id": run_id, "source": closure["source"],
                "native_response_closed_reason": closure["native_response_closed_reason"],
                "native_default_run_verified": True, "expiry_revision": expiry_revision,
                "closed_revision": current.revision, "extra_closure_revision_count": 1,
                "finished_at": current.model_dump(mode="json")["finished_at"],
                "closed_updated_at": current.model_dump(mode="json")["updated_at"], "checked_at": checked_at.isoformat(),
                "terminal_response_intent_empty": True, "execution_lease_empty": True,
                "execution_generation_empty": True, "closure_projection_sha256": digest(closure),
                "all_other_state_fields_exact": True, "original_timeout_response_exact": True})
        expired.append({"run_id": run_id, "interaction_id": str(pending.interaction_id),
            "before_status": previous.status.value, "unfinished_state": current.status.value,
            "expires_at": pending.model_dump(mode="json")["expires_at"],
            "finished_at": current.model_dump(mode="json")["finished_at"], "checked_at": checked_at.isoformat(),
            "before_revision": previous.revision, "after_revision": current.revision,
            "changed_state_fields": sorted(changed), "root_event_unchanged": True,
            "root_event_sha256": digest(old["root_event"]),
            "retained_responses": [{"response_id": value.response_id, "sha256": digest(raw)}
                for value, raw in zip(retained, old_responses)],
            "added_timeout_response_id": timeout.response_id, "added_timeout_response_sha256": digest(new_responses[-1]),
            "timeout_error_code": HUB_INTERACTION_EXPIRED, "timeout_emission_key": emission,
            "mock_model_requests": 0, "blocked_network_attempts": 0})
    return {"natural_expiry_verified": bool(expired), "natural_expiry_evidence": expired,
        "strictly_unchanged_run_ids": unchanged, "retained_run_ids": sorted(before), "no_model_replay_verified": True,
        "native_response_closure_verified": bool(closures), "native_response_closure_evidence": closures,
        "run_record_closure_projection_added": closure_projection_added,
        "cold_start_intent_discard_verified": bool(abandoned), "cold_start_intent_discard_evidence": abandoned}


def retained_run_diagnostics(before, after):
    """Complete fixed-fixture states and added responses, with hashes for old payloads."""
    require(len(before) <= 8 and set(before) == set(after), "retained_diagnostic_run_budget")
    result = {}
    for run_id in sorted(before):
        old, new = before[run_id], after[run_id]
        require(max(len(old["responses"]), len(new["responses"])) <= 64, "retained_diagnostic_response_budget")
        added = new["responses"][len(old["responses"]):]
        require(len(added) <= 4 and all(len(encoded(value).encode()) <= 16384
            for value in (old["state"], new["state"], *added)), "retained_diagnostic_payload_budget")
        pending = old["state"].get("pending_interaction")
        mutable = {"status", "revision", "pending_interaction", "updated_at", "finished_at"}
        result[run_id] = {"before_state": old["state"], "after_state": new["state"],
            "changed_state_fields": sorted(key for key in set(old["state"]) | set(new["state"])
                if old["state"].get(key) != new["state"].get(key)),
            "all_other_state_fields_exact": {key: value for key, value in old["state"].items() if key not in mutable}
                == {key: value for key, value in new["state"].items() if key not in mutable},
            "root_event_unchanged": old["root_event"] == new["root_event"],
            "before_root_sha256": digest(old["root_event"]), "after_root_sha256": digest(new["root_event"]),
            "old_response_prefix_exact": new["responses"][:len(old["responses"])] == old["responses"],
            "before_responses": [{"response_id": value["response_id"], "sequence": value["sequence"],
                "kind": value["kind"], "sha256": digest(value)} for value in old["responses"]],
            "after_responses": [{"response_id": value["response_id"], "sequence": value["sequence"],
                "kind": value["kind"], "sha256": digest(value)} for value in new["responses"]],
            "added_responses": [{"response": value, "sha256": digest(value)} for value in added],
            "expected_timeout_emission": ("terminal:interaction_expired:" + pending["interaction_id"]
                if isinstance(pending, dict) else None), "native_response_closure": new.get("native_response_closure")}
    return {"contract": "fixed_retained_run_diagnostics_v1", "complete": True, "runs": result}


def retained_private_pin_diagnostics(owner, retained):
    from core.beichen_hub.contracts import sequence_canonical_hash
    pins = retained.get("old_framework_pins", [])
    require(len(pins) == 2, "sequence_old_framework_pins_missing")
    result = []
    for pin in pins:
        key = (pin["protocol_id"], pin["version"], pin["definition_hash"])
        actual = owner.app.sequence_activation_owner.store.protocols.get(key)
        actual_hash = None if actual is None else sequence_canonical_hash(actual.model_dump(mode="json"))
        result.append({"protocol_id": key[0], "version": key[1], "expected_definition_hash": key[2],
            "actual_definition_hash": actual_hash, "exact_resolved": actual is not None
                and actual_hash == key[2] and actual.model_dump(mode="json") == pin["definition"]})
    return {"complete": True, "passed": all(item["exact_resolved"] for item in result), "pins": result}


def retention_field_changes(before, after, *, limit=128):
    """Locate changes without printing credential JSON or private text values."""
    changes, complete = [], True
    safe = {"status", "revision", "version", "generation", "singleton", "beichen_core_enabled", "mode_id"}

    def atom(value, path):
        result = {"type": type(value).__name__, "sha256": digest(value)}
        if value is None or type(value) is bool or (type(value) is int and path and path[-1] in safe):
            result["value"] = value
        if isinstance(value, (str, list, dict)):
            result["length"] = len(value)
        return result

    def visit(old, new, path):
        nonlocal complete
        if old == new:
            return
        if len(changes) >= limit or len(path) > 24:
            complete = False
            return
        if isinstance(old, dict) and isinstance(new, dict) and len(set(old) | set(new)) <= 512:
            for key in sorted(set(old) | set(new)):
                if key not in old or key not in new:
                    if len(changes) >= limit:
                        complete = False
                        break
                    changes.append({"path": path + [key], "before_present": key in old, "after_present": key in new,
                        "before": atom(old.get(key), path + [key]), "after": atom(new.get(key), path + [key])})
                else:
                    visit(old[key], new[key], path + [key])
        elif isinstance(old, list) and isinstance(new, list) and max(len(old), len(new)) <= RETENTION_ROW_BUDGET:
            for index in range(max(len(old), len(new))):
                if index >= len(old) or index >= len(new):
                    if len(changes) >= limit:
                        complete = False
                        break
                    changes.append({"path": path + [str(index)], "before_present": index < len(old), "after_present": index < len(new),
                        "before": atom(old[index] if index < len(old) else None, path),
                        "after": atom(new[index] if index < len(new) else None, path)})
                else:
                    visit(old[index], new[index], path + [str(index)])
        else:
            changes.append({"path": path, "before": atom(old, path), "after": atom(new, path)})
    visit(before, after, [])
    return {"complete": complete, "changed_fields": changes, "private_text_and_credentials_output": False}


def stable_table_diagnostics(host, before, after):
    result = {}
    with host.database.transaction(write=False) as db:
        initial_changes = db.total_changes
        for table in STABLE_TABLES:
            old, new = before[table], after[table]
            info = db.execute('PRAGMA table_info("' + table + '")').fetchall()
            keys = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
            require(keys and old["columns"] == new["columns"] and set(keys) <= set(old["columns"]), "stable_diagnostic_key_missing")
            require(max(len(old["rows"]), len(new["rows"])) <= RETENTION_ROW_BUDGET, "stable_diagnostic_row_budget")
            positions = [old["columns"].index(key) for key in keys]
            def index(rows):
                values = {tuple(row[position] for position in positions): row for row in rows}
                require(len(values) == len(rows), "stable_diagnostic_duplicate_key")
                return values
            left, right = index(old["rows"]), index(new["rows"])
            def identifier(key):
                return {name: value for name, value in zip(keys, key)}
            changed = []
            for key in sorted(set(left) & set(right), key=encoded):
                if left[key] == right[key]:
                    continue
                columns = []
                for name, a, b in zip(old["columns"], left[key], right[key]):
                    if a == b:
                        continue
                    detail = {"column": name, **retention_field_changes({name: a}, {name: b})}
                    if name.endswith("_json") and isinstance(a, str) and isinstance(b, str):
                        if max(len(a.encode()), len(b.encode())) <= 65536:
                            try:
                                detail["json_fields"] = retention_field_changes(json.loads(a), json.loads(b))
                            except (ValueError, TypeError):
                                detail["json_decode_failed"] = True
                        else:
                            detail["json_field_budget_exceeded"] = True
                    columns.append(detail)
                changed.append({"key": identifier(key), "columns": columns})
            result[table] = {"exact": old == new, "primary_key_columns": keys,
                "missing": [identifier(key) for key in sorted(set(left) - set(right), key=encoded)],
                "added": [identifier(key) for key in sorted(set(right) - set(left), key=encoded)], "changed": changed,
                "old_rows_retained_exact": all(key in right and left[key] == right[key] for key in left)}
        require(db.total_changes == initial_changes, "stable_diagnostic_wrote_database")
    return {"complete": True, "tables": result, "database_changes": 0}


def verify_persona_evolution(before, current, diagnostic):
    from core.beichen_hub.contracts import PersonaState
    old, new = PersonaState.model_validate(before["persona"]), PersonaState.model_validate(current["persona"])
    old_modes, new_modes = old.active_work_modes, new.active_work_modes
    valid = {item.mode_id for item in old.work_modes}
    checks = {"static_exact": old.model_dump(mode="json", exclude={"active_work_modes"})
            == new.model_dump(mode="json", exclude={"active_work_modes"}),
        "old_conversation_selections_exact": all(new_modes.get(key) == value for key, value in old_modes.items()),
        "new_selections_valid": all(isinstance(key, str) and key.strip() and type(value) is int and value in valid
            for key, value in new_modes.items()), "history_bytes_exact": before["persona_history"] == current["persona_history"]}
    diagnostic.update(contract="persona_static_and_existing_selections_exact_v1", checks=checks,
        added_conversation_selections=[{"scope_sha256": digest(key), "mode_id": new_modes[key]}
            for key in sorted(set(new_modes) - set(old_modes))],
        field_changes=retention_field_changes(before["persona"], current["persona"]))
    for label, value in (("before", before), ("after", current)):
        raw = bytes.fromhex(value["persona_bytes"])
        require(len(raw) <= 1024 * 1024, "persona_retention_byte_budget")
        document = json.loads(raw)
        state = PersonaState.model_validate(document)
        checks[label + "_file_matches_snapshot"] = document == state.model_dump(mode="json") == value["persona"]
    diagnostic["passed"] = all(checks.values())
    require(diagnostic["passed"], "persona_static_or_old_selection_not_retained")
    return {"contract": diagnostic["contract"], "only_allowed_change": "additional_valid_conversation_selections",
        "static_and_history_exact": True, "old_conversation_selections_exact": True}


def verify_initial_self_addition(host, before, current, install):
    """Accept only the reserved first bootstrap; compare every original row unchanged."""
    proof = check_alignment_self(host, install, bootstrap_only=True)
    workspace = host.cognition_scope.workspace_id
    old, new = (snapshot["datasets"]["relationships"] for snapshot in (before, current))
    require(all(page["offset"] == 0 and page["truncated"] is False and page["next_offset"] is None
        for page in (old, new)), "self_upgrade_relationship_pages_not_complete")

    def reserved(record):
        index = record.get("channel_identity_index") or {}
        return (record["record_id"] == SELF_PID or record.get("person_id") == SELF_PID
            or SELF_KEY in index or SELF_CHANNEL[2] in index.values())

    require(not any(map(reserved, old["records"])), "self_upgrade_old_relationship_reservation")
    added = [row for row in new["records"] if reserved(row)]
    require(len(added) == 1 and digest(added[0]) == proof["record_sha256"], "self_upgrade_relationship_delta")
    retained = {**current["datasets"], "relationships": {**new,
        "records": [row for row in new["records"] if not reserved(row)]}}
    require(encoded(retained) == encoded(before["datasets"]), "self_upgrade_old_datasets_changed")

    old, new = (snapshot["stable_tables"][SELF_BINDINGS_TABLE] for snapshot in (before, current))
    expected = {"workspace_id": workspace, "account_key": SELF_KEY, "account_value": SELF_CHANNEL[2],
        "record_id": SELF_PID, "person_id": SELF_PID, "created_at_unix_ms": proof["issuance_time"],
        "updated_at_unix_ms": proof["issuance_time"]}
    columns = old["columns"]
    require(columns == new["columns"] and len(columns) == len(expected) and set(columns) == set(expected),
        "self_upgrade_binding_columns")
    for row in old["rows"]:
        binding = dict(zip(columns, row))
        require(binding["workspace_id"] != workspace or (binding["account_key"] != SELF_KEY
            and binding["account_value"] != SELF_CHANNEL[2]
            and SELF_PID not in (binding["record_id"], binding["person_id"])),
            "self_upgrade_old_binding_reservation")
    exact_addition = encoded([expected[column] for column in columns])
    added = [row for row in new["rows"] if encoded(row) == exact_addition]
    require(len(added) == 1, "self_upgrade_exact_binding_addition")
    require(encoded([row for row in new["rows"] if encoded(row) != exact_addition]) == encoded(old["rows"]),
        "self_upgrade_old_bindings_changed")
    return {**proof, "contract": "only_reserved_self_bootstrap_added_v1", "old_relationship_rows_exact": True,
        "old_binding_rows_exact": True, "every_other_dataset_exact": True}


def seed_memory_readbacks(host, before, current):
    old = before["formal_memory"]
    require(isinstance(old.get("records"), list) and len(old["records"]) <= 50, "seed_memory_record_budget")
    identifiers = [item["record_id"] for item in old["records"]]
    require(len(identifiers) == len(set(identifiers)), "seed_memory_duplicate_id")
    rows = []
    for value in old["records"]:
        row = {"record_id": value["record_id"], "origin_m01_seq": value["origin_m01_seq"], "revision": value["revision"]}
        try:
            actual = host.memory.get_formal_memory(host.scope, value["record_id"], model_recall=False)
            row.update(present=actual is not None, exact=actual == value, expected_sha256=digest(value), actual_sha256=digest(actual),
                field_changes=retention_field_changes(value, actual))
        except Exception as error:
            row.update(present=None, exact=False, error_type=type(error).__name__, error_code=getattr(error, "code", None))
        rows.append(row)
    shape = {key: value for key, value in old.items() if key not in {"records", "output_bytes", "next_offset", "truncated"}}
    actual_shape = {key: value for key, value in current["formal_memory"].items()
        if key not in {"records", "output_bytes", "next_offset", "truncated"}}
    return {"contract": "original_scope_verified_seed_memory_ids_v1", "passed": shape == actual_shape and all(row["exact"] for row in rows),
        "query_shape_exact": shape == actual_shape, "records": rows, "original_get_formal_memory": True, "model_recall": False,
        "current_query_record_ids": [item["record_id"] for item in current["formal_memory"]["records"]],
        "current_query_truncated": current["formal_memory"]["truncated"], "page_equality_claimed": False}


def load_active_use_capture(baseline, install):
    expected, path = ACTIVE_USE_CAPTURE, ACTIVE_USE_CAPTURE_PATH
    require(baseline["nonce"] == expected["fixture_nonce"] and all(install[key] == baseline["install"][key]
        for key in ("uid", "files_dir", "signing_sha256")), "active_capture_identity_install_binding")
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 4 * 1024 * 1024, "active_capture_file_missing_or_budget")
    raw = path.read_bytes()
    value = json.loads(raw)
    require(all(value.get(key) == expected[key] for key in expected if key != "readonly_sha256"), "active_capture_lineage")
    readonly = value.get("readonly")
    require(isinstance(readonly, dict) and digest(readonly) == expected["readonly_sha256"]
        and readonly.get("ok") is True and type(readonly.get("model_requests_started_by_probe")) is int
        and readonly["model_requests_started_by_probe"] == 0, "active_capture_readonly_proof")
    return {"contract": "fixed_original_prelive_readonly_capture_v1", "source_path": str(path),
        "source_report_sha256": hashlib.sha256(raw).hexdigest(), "readonly_sha256": digest(readonly),
        "lineage": dict(expected), "capture": readonly, "paid_batch_passed_claimed": False}


def model_set_projection(definition):
    """A comparison copy only; ModelSpec's two sets have no stored ordering contract."""
    from mobile_channel_catalog import MobileChannelCatalog
    require(isinstance(definition, dict) and "api_key" not in definition
        and "credential_value" not in definition, "active_catalog_secret_shape")
    try:
        MobileChannelCatalog._validate_definition(definition)
    except Exception:
        raise AssertionError("upgrade_probe.active_catalog_definition_invalid") from None
    value = json.loads(encoded(definition))
    for model in value["models"]:
        for field in ("operations", "capabilities"):
            values = model.get(field, [])
            require(isinstance(values, list) and all(isinstance(item, str) for item in values)
                and len(set(values)) == len(values), "active_catalog_model_set_shape")
            model[field] = sorted(set(values))
    return value


def channel_comparison_row(row):
    return {**row, "channel": model_set_projection(row["channel"])}


def catalog_context(snapshot):
    return {key: value for key, value in snapshot.items() if key not in {"channels", "builtin_speech_channels"}}


def test_channel_locator(catalog):
    """Protected-store references only, never a credential resolution or key export."""
    with catalog._authorized(), catalog.database.transaction(write=False) as db:
        changes = db.total_changes
        protected = catalog._protected_rows(db).get(TEST_CHANNEL_ID)
        require(protected is not None and protected[0] == 1, "active_catalog_test_protected_locator_missing")
        require(db.total_changes == changes, "active_catalog_test_locator_query_wrote")
    return {"channel_id": TEST_CHANNEL_ID, "credential_generation": protected[0], "vault_ref": protected[1]}


def make_test_channel_manifest(snapshot, locator, *, nonce, install, identity_sha256, anchor):
    rows = [row for row in snapshot["channels"] if row["channel"]["channel_id"] == TEST_CHANNEL_ID]
    require(len(rows) == 1, "active_catalog_test_channel_missing")
    model_set_projection(rows[0]["channel"])
    return json.loads(encoded({"schema_version": TEST_CHANNEL_MANIFEST_SCHEMA,
        "scope": "test_only_not_production_configuration",
        "provenance": {"source": "approved_isolated_native_protected_catalog_snapshot",
            "fixture_nonce": nonce, "identity_stable_ids_sha256": identity_sha256,
            "install_binding": {key: install[key] for key in ("uid", "files_dir", "signing_sha256")},
            "exported_version_code": install["version_code"], "exported_version_name": install["version_name"],
            "original_prelive_readonly_sha256": anchor["readonly_sha256"],
            "approval_basis": "latest_user_approved_test_channel_baseline_segregation",
            "historical_full_test_channel_definition_retention": "not_proven_by_order_sensitive_digest_only",
            "catalog_snapshot_query_only": True, "identity_unlock_may_update_authentication_state": True,
            "owner_reopen_may_initialize_storage": True, "secret_values_exported": False},
        "channel": rows[0], "credential_locator": locator, "catalog_context": catalog_context(snapshot)}))


def load_test_channel_manifest(directory, expected_sha256, baseline, install):
    require(re.fullmatch(r"[0-9a-f]{64}", expected_sha256 or "") is not None,
        "active_catalog_test_manifest_digest_required")
    directory = Path(directory).resolve()
    path = directory / TEST_CHANNEL_MANIFEST_PATH
    require(path.is_file() and not any(part.is_symlink() for part in (path, *path.parents))
        and directory in path.resolve().parents and path.stat().st_size <= 65536,
        "active_catalog_test_manifest_missing_or_budget")
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected_sha256, "active_catalog_test_manifest_digest_changed")
    value = json.loads(raw)
    source = value.get("provenance", {})
    require(source.get("fixture_nonce") == baseline["nonce"] == ACTIVE_USE_CAPTURE["fixture_nonce"]
        and source.get("identity_stable_ids_sha256") == digest(baseline["identity"])
        and source.get("install_binding") == {key: install[key] for key in ("uid", "files_dir", "signing_sha256")}
        == {key: baseline["install"][key] for key in ("uid", "files_dir", "signing_sha256")},
        "active_catalog_test_manifest_identity_install_binding")
    return value


def verify_active_catalog(before, current, anchor, *, diagnostic=None, test_manifest=None, protected_locator=None):
    from mobile_speech import builtin_speech_projection
    def without_verified_endpoint_defaults(snapshot):
        require(isinstance(snapshot, dict), "active_catalog_control_context_changed")
        if "endpoint_defaults" in snapshot:
            defaults = snapshot["endpoint_defaults"]
            require(isinstance(defaults, dict) and set(defaults) == {"version", "providers"}
                and type(defaults["version"]) is int and defaults["version"] == 1
                and isinstance(defaults["providers"], dict)
                and digest(defaults) == "1ddfb1ba69794a68eb80386a259fb55fe813348c16502c1d0d9fa3ba1e42b922",
                "active_catalog_endpoint_defaults_changed")
        return {key: value for key, value in snapshot.items() if key != "endpoint_defaults"}

    require(anchor is not None, "active_catalog_anchor_missing")
    old, new = before["channels"], current["channels"]
    old_context = without_verified_endpoint_defaults(old)
    new_context = without_verified_endpoint_defaults(new)
    original = {item["channel"]["channel_id"]: item for item in old["channels"]}
    actual = {item["channel"]["channel_id"]: item for item in new["channels"]}
    require(set(original) == {"LABELLED-retained-channel"} and len(actual) == len(new["channels"])
        and set(original) <= set(actual), "active_catalog_seed_channel_changed")
    derived_changes = []
    for key, saved in original.items():
        row = actual[key]
        require(channel_comparison_row({name: value for name, value in saved.items()
                if name not in {"available", "unavailable_reason"}})
            == channel_comparison_row({name: value for name, value in row.items()
                if name not in {"available", "unavailable_reason"}}),
            "active_catalog_seed_channel_changed")
        if (saved["available"], saved["unavailable_reason"]) != (row["available"], row["unavailable_reason"]):
            require(saved["available"] is False and saved["unavailable_reason"] == "nonlocal_permission_required"
                and old["model_permissions"]["nonlocal_allowed"] is False and new["model_permissions"]["nonlocal_allowed"] is True
                and row["available"] is True and row["unavailable_reason"] is None, "active_catalog_unproved_availability_change")
            derived_changes = ["available", "unavailable_reason"]
    for snapshot in (old, new):
        local_allowed = snapshot["model_permissions"]["local_allowed"]
        require(type(local_allowed) is bool and snapshot["owner"] == "beichen"
            and encoded(snapshot.get("builtin_speech_channels")) == encoded([builtin_speech_projection(local_allowed)]),
            "active_catalog_builtin_speech_projection_changed")
    fields = {"owner", "catalog_revision", "channels", "bindings", "model_permissions", "builtin_speech_channels"}
    require({key: value for key, value in old_context.items() if key not in fields}
        == {key: value for key, value in new_context.items() if key not in fields}, "active_catalog_unanchored_field_changed")
    expected = anchor["capture"]["catalogs"]["beichen"]
    expected_rows = {item["channel_id"]: item for item in expected["channels"]}
    require(set(actual) == set(expected_rows) == set(original) | {TEST_CHANNEL_ID}
        and len(expected_rows) == len(expected["channels"]) == expected["channel_count"]
        and new["catalog_revision"] == expected["catalog_revision"] == 7
        and new["owner"] == expected["owner"] == "beichen", "active_catalog_channel_inventory_changed")
    require(isinstance(test_manifest, dict) and test_manifest.get("schema_version") == TEST_CHANNEL_MANIFEST_SCHEMA
        and test_manifest.get("scope") == "test_only_not_production_configuration",
        "active_catalog_test_manifest_required")
    source = test_manifest.get("provenance", {})
    require(source.get("source") == "approved_isolated_native_protected_catalog_snapshot"
        and source.get("original_prelive_readonly_sha256") == anchor["readonly_sha256"]
        and source.get("approval_basis") == "latest_user_approved_test_channel_baseline_segregation"
        and source.get("historical_full_test_channel_definition_retention") == "not_proven_by_order_sensitive_digest_only"
        and source.get("catalog_snapshot_query_only") is True and source.get("secret_values_exported") is False
        and source.get("identity_unlock_may_update_authentication_state") is True
        and source.get("owner_reopen_may_initialize_storage") is True, "active_catalog_test_manifest_provenance")
    test_row = actual[TEST_CHANNEL_ID]
    require(test_row["channel"]["adapter"] == test_row["channel"]["provider_id"] == "volcengine"
        and channel_comparison_row(test_row) == channel_comparison_row(test_manifest["channel"]),
        "active_catalog_test_channel_changed")
    credential = test_row["credential"]
    from core.yichen_llm_workbench.v2.credential_store import channel_credential_ref
    require(credential == {"credential_ref": channel_credential_ref(TEST_CHANNEL_ID), "generation": 1,
        "storage": "android_keystore", "remembered": True, "credential_present": True, "restore_error": None}
        and test_row["available"] is True and test_row["unavailable_reason"] is None,
        "active_catalog_test_key_unavailable")
    require(isinstance(protected_locator, dict) and protected_locator == test_manifest.get("credential_locator")
        and set(protected_locator) == {"channel_id", "credential_generation", "vault_ref"}
        and protected_locator["channel_id"] == TEST_CHANNEL_ID and protected_locator["credential_generation"] == 1
        and isinstance(protected_locator["vault_ref"], str)
        and re.fullmatch(r"channel\.[0-9a-f]{32}\.[0-9a-f]{32}\.1\.[0-9a-f]{32}", protected_locator["vault_ref"]) is not None,
        "active_catalog_test_protected_locator_changed")
    require(catalog_context(new_context) == without_verified_endpoint_defaults(test_manifest.get("catalog_context"))
        and digest(new["model_permissions"]) == expected["model_permissions_sha256"],
        "active_catalog_control_context_changed")
    require(set(old["bindings"]) == set(new["bindings"]) == {"beichen"}
        and set(old["bindings"]["beichen"]) == set(new["bindings"]["beichen"]), "active_catalog_binding_shape_changed")
    test_models = {model["model_id"] for model in test_row["channel"]["models"]}
    for role, selection in new["bindings"]["beichen"].items():
        if selection != old["bindings"]["beichen"][role]:
            require(isinstance(selection, dict) and set(selection) == {"channel_id", "model_id"}
                and selection["channel_id"] == TEST_CHANNEL_ID and selection["model_id"] in test_models,
                "active_catalog_unapproved_binding_change")
    selected = new["bindings"]["beichen"].get("primary_chat")
    if selected is not None:
        definition = actual[selected["channel_id"]]["channel"]
        model, = [item for item in definition["models"] if item["model_id"] == selected["model_id"]]
        selected = {**selected, "adapter": definition["adapter"], "physical_route_sha256": digest({
            "provider_id": definition["provider_id"], "adapter": definition["adapter"],
            "base_url": definition["base_url"], "provider_model": model["provider_model"]})}
    require(selected == expected["selected"], "active_catalog_selected_route_changed")
    for key, row in actual.items():
        summary, definition = expected_rows[key], row["channel"]
        require(summary["adapter"] == definition["adapter"] and summary["channel_role"] == definition["channel_role"]
            and summary["model_ids"] == [model["model_id"] for model in definition["models"]]
            and summary["credential"] == {name: row["credential"][name] for name in
                ("generation", "storage", "remembered", "credential_present")}
            and summary["available"] == row["available"] is True and row["unavailable_reason"] is None
            and row["credential"]["restore_error"] is None, "active_catalog_original_metadata_changed")
    if diagnostic is not None:
        diagnostic.update(actual_semantic_rows_sha256=digest([channel_comparison_row(row) for row in new["channels"]]),
            original_projection_sha256=expected["catalog_sha256"],
            historical_full_test_channel_definition_retention="not_proven_by_order_sensitive_digest_only",
            comparison="model_operations_and_capabilities_are_sets_all_other_arrays_ordered",
            separated_test_channel_id=TEST_CHANNEL_ID, protected_locator_exact=True,
            source_snapshot_unchanged=True, secret_values_exported=False)
    return {"contract": "seed_channel_exact_and_external_approved_test_channel_v1", "seed_channel_definition_and_full_credential_exact": True,
        "only_derived_seed_fields_changed": derived_changes,
        "builtin_speech_projection_verified_before_and_after": True,
        "catalog_revision": new["catalog_revision"], "separated_test_channel_id": TEST_CHANNEL_ID,
        "external_test_channel_definition_semantic_and_credential_locator_exact": True,
        "historical_full_test_channel_definition_retention": "not_proven_by_order_sensitive_digest_only",
        "approval_basis": source["approval_basis"], "model_operations_and_capabilities_compared_as_sets": True,
        "readonly_sha256": anchor["readonly_sha256"]}


def verify_memory_prefix(owner, host, before, current, anchor, diagnostic):
    import sqlite3
    from contextlib import closing
    from core.beichen_hub.experience_journal.contracts import ExperienceEntry
    from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri
    from mobile_information_journal import _OWNER
    require(anchor is not None, "memory_prefix_anchor_missing")
    scopes = sorted({scope.workspace_id for scope in host.cognition_scopes})
    expected = anchor["capture"]["retention_baseline"]
    require(scopes == [host.scope.workspace_id] and digest(scopes)
        == expected["initialized_user_stores"]["authorized_scope_sha256"], "memory_prefix_scope_changed")
    root_scopes = {value["root_event"]["source"]["metadata"].get("beichen_trusted_host_scope", {}).get("workspace_id")
        for value in before["runs"].values()}
    require(root_scopes == set(scopes), "memory_prefix_original_root_scope")
    diagnostic.update(contract="single_original_scope_deterministic_memory_prefix_v1", scope_sha256=digest(scopes),
        prefix_selection="earliest_unique_origin_m01_seq_not_subset_search", records=[], physical_tables={})
    with closing(sqlite3.connect(sqlite_file_uri(host.database.path) + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows = [dict(row) for row in db.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? "
            "ORDER BY origin_m01_seq,canonical_memory_id LIMIT ?", (scopes[0], RETENTION_ROW_BUDGET + 1))]
        require(len(rows) <= RETENTION_ROW_BUDGET and sum(len(encoded(row).encode()) for row in rows) <= RETENTION_BYTE_BUDGET,
            "memory_prefix_read_budget")
        sequences = [row["origin_m01_seq"] for row in rows]
        require(all(type(value) is int and value > 0 for value in sequences)
            and sequences == sorted(set(sequences)), "memory_prefix_sequence_not_unique")
        count = expected["memory_content"]["tables"]["formal_memory_records"]["record_count"]
        require(type(count) is int and 0 < count <= len(rows), "memory_prefix_rows_missing")
        prefix = rows[:count]
        identifiers = {row["canonical_memory_id"] for row in prefix}
        require(len(identifiers) == count, "memory_prefix_duplicate_id")
        marks = ",".join("?" for _ in identifiers)
        revisions = [dict(row) for row in db.execute("SELECT * FROM formal_memory_revisions WHERE workspace_id=? "
            "AND canonical_memory_id IN (" + marks + ") ORDER BY canonical_memory_id,revision LIMIT ?",
            (scopes[0], *sorted(identifiers), RETENTION_ROW_BUDGET + 1))]
        require(len(revisions) <= RETENTION_ROW_BUDGET and sum(len(encoded(row).encode()) for row in revisions) <= RETENTION_BYTE_BUDGET,
            "memory_prefix_read_budget")
        for table, values in (("formal_memory_records", prefix), ("formal_memory_revisions", revisions)):
            fingerprint = hashlib.sha256()
            for row in sorted(values, key=lambda row: (row["workspace_id"], row["canonical_memory_id"], row["revision"])):
                fingerprint.update((encoded({"scope_sha256": digest(row["workspace_id"]), "record_id": row["canonical_memory_id"],
                    "revision": row["revision"], "physical_row_sha256": digest(row)}) + "\n").encode())
            saved = expected["memory_content"]["tables"][table]
            actual = {"record_count": len(values), "complete_physical_rows_sha256": fingerprint.hexdigest()}
            diagnostic["physical_tables"][table] = {"expected": saved, "actual": actual, "exact": actual == saved}
        require(db.total_changes == 0, "memory_prefix_database_written")
    # The public get path verifies all source closures; it does not admit/replay work.
    high, old_high = current["producer_high_watermark"], before["producer_high_watermark"]
    require(type(high) is int and type(old_high) is int and 0 < old_high <= high <= RETENTION_ROW_BUDGET
        and current["m01_watermark"] == high and before["m01_watermark"] == old_high, "memory_prefix_watermark_regressed")
    entries, cursor = {}, 0
    while cursor < high:
        page = owner.app.experience_journal.page(cursor=cursor, limit=50)
        require(page.cursor == cursor and page.high_watermark == high and page.items, "memory_prefix_producer_page")
        for entry in page.items:
            require(isinstance(entry, ExperienceEntry) and entry.sequence == len(entries) + 1
                and entry.sequence <= high, "memory_prefix_producer_gap_or_damage")
            entries[entry.sequence] = entry
        require(page.next_cursor == len(entries) and page.next_cursor > cursor, "memory_prefix_producer_cursor")
        cursor = page.next_cursor
    diagnostic["producer"] = {"old_high_watermark": old_high, "current_high_watermark": high,
        "current_m01_watermark": current["m01_watermark"], "verified_sequence_start": 1, "verified_sequence_end": cursor,
        "contiguous": cursor == high, "replay_performed": False}
    for row in rows:
        detail = {"record_id": row["canonical_memory_id"], "revision": row["revision"], "origin_m01_seq": row["origin_m01_seq"],
            "anchored_prefix": row["canonical_memory_id"] in identifiers, "source_verified": False}
        diagnostic["records"].append(detail)
        try:
            actual = host.memory.get_formal_memory(host.scope, row["canonical_memory_id"], model_recall=False)
            entry = entries.get(row["origin_m01_seq"])
            detail["source_verified"] = (actual is not None and actual["record_id"] == row["canonical_memory_id"]
                and actual["origin_m01_seq"] == row["origin_m01_seq"] and actual["revision"] == row["revision"]
                and entry is not None and entry.producer_id == _OWNER and entry.content_hash == row["origin_m01_journal_content_hash"]
                and entry.idempotency_key == "final-information:" + row["origin_m01_information_id"] + ":" + row["origin_m01_final_hash"])
            detail["journal_entry_id"] = None if entry is None else entry.entry_id
            detail["journal_content_hash"] = None if entry is None else entry.content_hash
        except Exception as error:
            detail.update(error_type=type(error).__name__, error_code=getattr(error, "code", None))
    diagnostic["passed"] = (all(item["exact"] for item in diagnostic["physical_tables"].values())
        and all(item["source_verified"] for item in diagnostic["records"]))
    require(diagnostic["passed"], "memory_prefix_or_source_changed")
    return {"contract": diagnostic["contract"], "anchored_record_ids": sorted(identifiers),
        "old_physical_records_and_revisions_exact": True, "all_current_sources_verified": True,
        "producer_contiguous": True, "readonly_sha256": anchor["readonly_sha256"]}


def verify_core_evolution(host, before, current, anchor, diagnostic):
    require(anchor is not None, "core_evolution_anchor_missing")
    table = "mobile_governance_state"
    old, new = before["stable_tables"][table], current["stable_tables"][table]
    require(old["columns"] == new["columns"] and set(old["columns"]) == {"singleton", "revision", "beichen_core_enabled"}
        and len(old["rows"]) == len(new["rows"]) == 1, "core_evolution_shape")
    a, b = dict(zip(old["columns"], old["rows"][0])), dict(zip(new["columns"], new["rows"][0]))
    captured = anchor["capture"]["phone_live_prerequisites"]
    require(a["singleton"] == b["singleton"] == 1 and type(a["revision"]) is int and type(b["revision"]) is int
        and 0 < b["revision"] - a["revision"] <= 64 and a["beichen_core_enabled"] in (0, 1)
        and type(captured.get("beichen_core_enabled")) is bool and captured["beichen_core_enabled"] is True
        and b["beichen_core_enabled"] == 1 and captured.get("source") == "original_owner_catalog_governance_and_roles_readonly"
        and type(captured.get("writes_performed")) is int and captured["writes_performed"] == 0, "core_evolution_unanchored_state")
    root_table = before["stable_tables"]["mobile_installation_root"]
    require(root_table == current["stable_tables"]["mobile_installation_root"] and len(root_table["rows"]) == 1,
        "core_evolution_original_root_changed")
    root = dict(zip(root_table["columns"], root_table["rows"][0]))
    status = host.governance.status()
    require(root["workspace_id"] == host.scope.workspace_id and root["person_id"] == status["person_id"]
        and status["beichen_core_enabled"] is True, "core_evolution_identity_binding")
    with host.database.transaction(write=False) as db:
        changes = db.total_changes
        rows = [dict(row) for row in db.execute("SELECT * FROM mobile_governance_audit WHERE revision>? AND revision<=? ORDER BY revision LIMIT 65",
            (a["revision"], b["revision"]))]
        require(db.total_changes == changes, "core_evolution_database_written")
    diagnostic.update(contract="original_signed_core_toggle_chain_v1", old_revision=a["revision"], current_revision=b["revision"], audits=[])
    require([row["revision"] for row in rows] == list(range(a["revision"] + 1, b["revision"] + 1)), "core_evolution_audit_gap")
    for row in rows:
        detail = {"revision": row["revision"], "operation": row["operation"], "person_id": row["person_id"],
            "created_at": row["created_at"], "reason_sha256": digest(row["reason"]), "verified": False}
        diagnostic["audits"].append(detail)
        try:
            require(row["operation"] == "set_beichen_core" and row["person_id"] == root["person_id"]
                and isinstance(row["reason"], str) and row["reason"].strip() and len(row["reason"].encode()) <= 4096
                and len(row["receipt_json"].encode()) <= 8192, "core_evolution_audit_binding")
            receipt = json.loads(row["receipt_json"])
            targets = [enabled for enabled in (False, True) if hashlib.sha256(
                ("set-beichen-core:" + str(enabled).lower() + ":" + row["reason"]).encode()).hexdigest() == receipt["proposal_hash"]]
            require(len(targets) == 1 and type(receipt["issued_at_unix_ms"]) is int
                and row["created_at"] <= receipt["issued_at_unix_ms"] < receipt["expires_at_unix_ms"], "core_evolution_signed_change")
            proposal = "root-override-" + str(row["created_at"])
            host.identity.verify_receipt(receipt, voter_person_id=root["person_id"], proposal_id=proposal,
                proposal_hash=receipt["proposal_hash"], purpose="override_content_adopt", decision="yes",
                now_unix_ms=receipt["issued_at_unix_ms"])
            detail.update(verified=True, enabled=targets[0], proposal_id=proposal, receipt_sha256=digest(receipt),
                historical_signature_only=True, current_authorization_issued=False)
        except Exception as error:
            detail.update(error_type=type(error).__name__, error_code=getattr(error, "code", None))
    diagnostic["passed"] = all(item["verified"] for item in diagnostic["audits"]) and diagnostic["audits"][-1].get("enabled") is True
    require(diagnostic["passed"], "core_evolution_signature_or_target")
    return {"contract": diagnostic["contract"], "only_allowed_table": table, "continuous_signed_revisions": True,
        "current_core_matches_original_prelive": True, "new_authorization_performed": False}


def verify_retention_with_diagnostics(owner, host, catalog, baseline, current, install, directory,
        retained_sequence, contract, report, *, test_channel_manifest=None):
    """Collect independent fixed-fixture proofs before re-raising the original first failure."""
    failures, checks = [], {}
    report["retention_checks"] = checks

    def check(name, operation):
        try:
            value = operation()
            checks[name] = {"passed": True}
            return value
        except Exception as error:
            message = str(error)
            checks[name] = {"passed": False, "error_type": type(error).__name__, "error_code":
                (message if message.startswith("upgrade_probe.") and len(message) < 200 else
                 getattr(error, "code", None) or "upgrade_probe.retention_check_failed")}
            failures.append(error)
            return None

    if contract:
        value = check("enabled_private_sequence", lambda: verify_enabled_sequence_upgrade(owner,
            retained_sequence, baseline["snapshot"]["enabled_private_sequence"], evidence=report["evidence"],
            target_version_code=install["version_code"]))
        if value is not None:
            current["enabled_private_sequence"] = value
        pins = check("retained_private_exact_pins", lambda: retained_private_pin_diagnostics(owner, retained_sequence))
        report["retained_private_exact_pins"] = pins or {"complete": False}
        if pins is not None:
            check("retained_private_exact_pins_resolved", lambda: require(pins["passed"], "sequence_old_framework_pin_not_resolved"))
    check("nonempty_datasets", lambda: require(all(value["records"] for value in current["datasets"].values()), "empty_dataset"))
    check("m01_producer", lambda: require(current["m01_watermark"] == current["producer_high_watermark"] > 0, "m01_producer_mismatch"))
    credential = current["channels"]["channels"][0]["credential"]
    check("channel_key_restored", lambda: require(credential["remembered"] and credential["storage"] == "android_keystore"
        and credential["credential_present"] and credential["restore_error"] is None, "channel_key_not_restored"))
    check("channel_secret_exact", lambda: require(catalog._secrets["LABELLED-retained-channel"][1].get_secret_value() == CHANNEL_KEY,
        "channel_secret_changed"))
    before_runs = baseline["snapshot"]["runs"]
    diagnostic = check("run_diagnostic_capture", lambda: retained_run_diagnostics(before_runs, current["runs"]))
    report["retained_run_diagnostics"] = diagnostic or {"complete": False}
    audits = check("cold_start_query_only_audit", lambda: cold_start_run_diagnostics(owner, host,
        before_runs, current["runs"], evidence=report["evidence"]))
    report["cold_start_run_diagnostics"] = audits if audits is not None else {"complete": False}
    anchors = check("preserved_timeout_anchor", lambda: load_passed_timeout_anchors(directory, baseline, install))
    report["preserved_timeout_anchors"] = anchors if anchors is not None else {"complete": False}
    comparison = check("retained_runs", lambda: compare_retained_runs(before_runs, current["runs"], evidence=report["evidence"],
        cold_start_audits=audits, timeout_anchors=anchors))
    if comparison is not None:
        report.update(comparison)
    previous = baseline["snapshot"]
    evolution, category_details = {}, {}
    report["accepted_normal_evolution"], report["category_diagnostics"] = evolution, category_details
    for key in sorted(set(previous) | set(current)):
        if key in {"runs", "stable_tables", "formal_memory"}:
            continue
        detail = retention_field_changes(previous.get(key), current.get(key))
        category_details[key] = detail
        check("diagnostic_budget_" + key, lambda detail=detail: require(detail["complete"], "retention_field_diagnostic_budget"))
    source_version, target_version = baseline.get("install", {}).get("version_code"), install.get("version_code")
    self_addition = None
    if type(source_version) is int and 0 < source_version < 80 and type(target_version) is int and target_version == 83:
        self_addition = check("reserved_self_bootstrap", lambda: verify_initial_self_addition(host, previous, current, install))
        if self_addition is not None:
            evolution["datasets"] = self_addition
    stable_for_anchor = current.get("stable_tables")
    if self_addition is not None:
        # The additive bootstrap has its own authenticated proof, not a prelive action.
        stable_for_anchor = {**stable_for_anchor, SELF_BINDINGS_TABLE: previous["stable_tables"][SELF_BINDINGS_TABLE]}
    active_keys = {"channels", "formal_memory", "m01_watermark", "producer_high_watermark", "stable_tables"}
    needs_anchor = any(previous.get(key) != (stable_for_anchor if key == "stable_tables" else current.get(key))
        for key in active_keys)
    active = check("fixed_prelive_readonly_capture", lambda: load_active_use_capture(baseline, install)) if needs_anchor else None
    if active is not None:
        report["active_use_readonly_anchor"] = {key: value for key, value in active.items() if key != "capture"}
    if all(key in previous and key in current for key in ("persona", "persona_bytes", "persona_history")):
        persona = {}
        report["persona_retention"] = persona
        proof = check("persona_static_and_old_selections", lambda: verify_persona_evolution(previous, current, persona))
        if proof is not None:
            for key in ("persona", "persona_bytes"):
                if previous[key] != current[key]:
                    evolution[key] = proof
    memory_seed = memory_prefix = None
    if "formal_memory" in previous and "formal_memory" in current:
        memory_seed = check("seed_memory_id_readbacks", lambda: seed_memory_readbacks(host, previous, current))
        report["seed_memory_retention"] = memory_seed or {"passed": False, "complete": False}
        if memory_seed is not None:
            check("seed_memory_ids_exact", lambda: require(memory_seed["passed"], "seed_memory_original_record_changed"))
        category_details["formal_memory"] = {"query_metadata_changes": retention_field_changes(
            {key: value for key, value in previous["formal_memory"].items() if key != "records"},
            {key: value for key, value in current["formal_memory"].items() if key != "records"}),
            "old_records": [] if memory_seed is None else memory_seed["records"]}
        if any(previous[key] != current[key] for key in ("formal_memory", "m01_watermark", "producer_high_watermark")):
            memory_detail = {}
            report["memory_prefix_retention"] = memory_detail
            memory_prefix = check("original_physical_memory_prefix_and_producer", lambda:
                verify_memory_prefix(owner, host, previous, current, active, memory_detail))
            if memory_prefix is not None and memory_seed is not None and memory_seed["passed"]:
                for key in ("formal_memory", "m01_watermark", "producer_high_watermark"):
                    if previous[key] != current[key]:
                        evolution[key] = {**memory_prefix, "all_original_seed_records_exact": True}
    if previous.get("channels") != current.get("channels"):
        catalog_detail = {}
        report["channel_retention_details"] = catalog_detail
        proof = check("seed_channel_and_original_prelive_catalog", lambda: verify_active_catalog(previous, current, active,
            diagnostic=catalog_detail, test_manifest=test_channel_manifest,
            protected_locator=test_channel_locator(catalog) if test_channel_manifest is not None else None))
        if proof is not None:
            evolution["channels"] = proof
    if "stable_tables" in previous and "stable_tables" in current:
        stable = check("stable_table_field_diagnostics", lambda: stable_table_diagnostics(host, previous["stable_tables"], current["stable_tables"]))
        category_details["stable_tables"] = stable or {"complete": False}
        accepted_tables = {} if self_addition is None else {SELF_BINDINGS_TABLE: self_addition}
        gov = "mobile_governance_state"
        if previous["stable_tables"][gov] != current["stable_tables"][gov]:
            core = {}
            report["core_evolution_retention"] = core
            proof = check("original_signed_core_toggle_chain", lambda: verify_core_evolution(host, previous, current, active, core))
            if proof is not None:
                accepted_tables[gov] = proof
        if accepted_tables:
            report["accepted_stable_table_evolution"] = accepted_tables
            if all(previous["stable_tables"][key] == current["stable_tables"][key]
                    for key in STABLE_TABLES if key not in accepted_tables):
                proof = (next(iter(accepted_tables.values())) if len(accepted_tables) == 1 else
                    {"contract": "independent_stable_table_evolution_v1", "table_proofs": accepted_tables})
                evolution["stable_tables"] = {**proof, "every_other_table_exact": True}
    categories = {}
    report["exact_categories"] = [key for key in current if key in previous and current[key] == previous[key]]
    for key in sorted(set(baseline["snapshot"]) | set(current)):
        if key == "runs":
            continue
        old, new = baseline["snapshot"].get(key), current.get(key)
        exact = key in baseline["snapshot"] and key in current and old == new
        categories[key] = {"passed": exact or key in evolution, "exact": exact,
            "comparison": "exact" if exact else "accepted_normal_evolution" if key in evolution else "unexplained_difference",
            "before_sha256": digest(old), "after_sha256": digest(new)}
        check("category_" + key, lambda key=key: require(categories[key]["passed"], "retention_mismatch_" + key))
    report["retention_category_results"] = categories
    audit = check("private_phone_dependency_audit", lambda: private_phone_dependency_audit(owner, evidence=report["evidence"]))
    report["private_phone_dependency_audit"] = audit or {"passed": False, "inventory_complete": False}
    if audit is not None:
        check("private_phone_exact_pins_resolved", lambda: require(audit["passed"], "private_phone_dependency_exact_pin_unresolved"))
    check("no_model_replay", lambda: require(report["evidence"]["mock_model_requests"] == 0, "unfinished_task_replayed"))
    check("no_network_attempt", lambda: require(report["evidence"]["blocked_network_attempts"] == 0, "network_attempt_detected"))
    report["retention_diagnostics_complete"] = True
    report["retention_checks_passed"] = not failures
    if failures:
        raise failures[0]


@contextmanager
def offline_transport(mode, evidence, *, sequence_fixture=None):
    import httpx
    from core.llm_core.remote_call.http_transport import HttpTransport
    from core.llm_core.remote_call.providers.openai import adapter
    original_transport = adapter.HttpTransport
    originals = {name: getattr(socket, name) for name in ("socket", "create_connection", "getaddrinfo")}
    original_send = httpx.Client.send
    original_async_send = httpx.AsyncClient.send

    def blocked(*args, **kwargs):
        evidence["blocked_network_attempts"] += 1
        raise AssertionError("upgrade_probe.network_forbidden")

    def handle(request):
        evidence["mock_model_requests"] += 1
        require(mode == "seed", "unfinished_task_replayed")
        require(request.url.host == "upgrade-probe.invalid" and request.method == "POST",
            "unexpected_model_route")
        payload = json.loads(request.content)
        users = [str(item.get("content", "")) for item in payload["messages"] if item["role"] == "user"]
        authoring = any(SEQUENCE_AUTHOR_PROMPT in value for value in users)
        pending = any("LABELLED-unfinished-input" in value for value in users)
        if authoring:
            require(sequence_fixture is not None and not pending, "sequence_fixture_unavailable")
            message, reason = sequence_fixture.message(payload)
        elif pending:
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "LABELLED-upgrade-input", "type": "function", "function": {
                    "name": "beichen_request_input", "arguments": encoded({"prompt": "LABELLED pending detail"})}}]}
            reason = "tool_calls"
        else:
            message, reason = {"role": "assistant", "content": "LABELLED synthetic retained assistant history"}, "stop"
        return httpx.Response(200, json={"id": "LABELLED-upgrade-http-fixture", "choices": [{
            "index": 0, "finish_reason": reason, "message": message}]})

    def fixture_send(client, request, *args, **kwargs):
        require(isinstance(client._transport, httpx.MockTransport), "real_http_forbidden")
        return original_send(client, request, *args, **kwargs)

    async def reject_async(*args, **kwargs):
        return blocked(*args, **kwargs)

    try:
        for name in originals:
            setattr(socket, name, blocked)
        httpx.Client.send, httpx.AsyncClient.send = fixture_send, reject_async
        adapter.HttpTransport = lambda **kwargs: HttpTransport(**kwargs, transport=httpx.MockTransport(handle))
        yield
    finally:
        adapter.HttpTransport = original_transport
        httpx.Client.send, httpx.AsyncClient.send = original_send, original_async_send
        for name, original in originals.items():
            setattr(socket, name, original)


class StorageFixture:
    """Bounded port of the existing six-chain typed storage fixture, not model QA."""
    def __init__(self, host):
        from xingshi_business_contracts import BUSINESS_STEP
        self.host, self.scope = host, host.scope
        self.store = host.ensure_business()
        self.artifacts = host.ensure_formal_kernel().artifacts
        self.binding = host.formal_request("xingshi.formal.binding", {})
        self.route = {"channel_id": "android_primary", "model_id": "primary",
            "generation": host.app.llm_core_runtime.health_snapshot()["generation"]}
        self.steps, self.now, self.sequence = BUSINESS_STEP, host.now(), 0

    def start(self, run, kind, input_hash):
        lease = self.store.jobs.claim(self.scope, "LABELLED-storage-worker", self.now,
            {"max_concurrent": 1, "lease_duration_ms": 600000})
        require(lease is not None and lease["job"]["job_id"] == run["job_id"], "fixture_job_claim")
        step = next(item for item in lease["job"]["steps"] if item["step_id"] == lease["job"]["current_step_id"])
        fence = {"job_id": run["job_id"], "worker_id": "LABELLED-storage-worker", "step_id": step["step_id"],
            "step_kind": kind, "attempt": step["attempt"]}
        self.store.start_step(self.scope, {"run_id": run["run_id"], "step_id": step["step_id"],
            "step_kind": kind, "attempt": step["attempt"], "input_sha256": input_hash,
            "input_artifact_refs": [], "now_unix_ms": self.now}, fence=fence)
        return fence

    def finish(self, run, fence, input_hash, output_hash, beichen_run_id=None):
        self.store.finish_step(self.scope, {"run_id": run["run_id"], "step_id": fence["step_id"],
            "attempt": fence["attempt"], "input_sha256": input_hash, "status": "completed",
            "output_sha256": output_hash, "output_artifact_ref": "LABELLED-checkpoint",
            "beichen_run_id": beichen_run_id, "error_code": None, "now_unix_ms": self.now}, fence=fence)
        self.store.jobs.complete_step(self.scope, run["job_id"], "LABELLED-storage-worker", self.now,
            {"completed_units": 1, "total_units": 1})

    def barrier(self, run, fence, kind, evidence):
        self.store.record_barrier(self.scope, {"run_id": run["run_id"], "barrier_id": "barrier-" + kind,
            "barrier_kind": kind, "status": "satisfied", "evidence": evidence, "now_unix_ms": self.now}, fence=fence)

    def execute(self, kind, period, **arrays):
        from core.beichen_hub.xingshi_graph import formal_analysis as original
        from xingshi_business_contracts import period_window, sha_parts
        self.sequence += 1
        run_id, job_id = "LABELLED-retention-run-" + str(self.sequence), "LABELLED-retention-job-" + str(self.sequence)
        start, end = period_window(kind, period, "Asia/Hong_Kong")
        run = self.store.claim_period(self.scope, {"run_id": run_id, "job_id": job_id,
            "workspace_id": self.scope.workspace_id, "task_kind": kind, "period_key": period,
            "trigger_kind": "manual", "timezone_name": "Asia/Hong_Kong", "window_start_unix_ms": start,
            "window_end_exclusive_unix_ms": end, **{key: self.binding[key] for key in (
                "graph_id", "graph_hash", "binding_version", "prompt_bundle_hash")},
            "output_contract_version": 1, "route": self.route, "now_unix_ms": self.now})
        kinds = ("preflight", "source_manifest", self.steps[kind], "contribution_commit", "finalize")
        steps = [{"step_id": f"{index:02}-" + value.replace("_", "-"),
            "operation": "xingshi.formal." + ("commit" if value == "contribution_commit" else value),
            "state": "pending", "replay_policy": "checkpointed" if value == self.steps[kind] else "idempotent",
            "checkpoint_ref": "LABELLED-checkpoint" if value == self.steps[kind] else None,
            "attempt": 0, "max_attempts": 3, "progress": {"completed_units": 0, "total_units": 1},
            "error": None, "started_at_unix_ms": None, "finished_at_unix_ms": None}
            for index, value in enumerate(kinds, 1)]
        self.store.jobs.enqueue(self.scope, {"trace": {"trace_id": "0123456789abcdef0123456789abcdef", "span_id": "0123456789abcdef"},
            "job_id": job_id, "job_type": "xingshi.formal." + kind, "workspace_id": self.scope.workspace_id,
            "created_by": self.scope.person_id, "state": "created", "steps": steps, "current_step_id": None,
            "progress": {"completed_units": 0, "total_units": 1}, "cancellation": None, "error": None,
            "created_at_unix_ms": self.now, "updated_at_unix_ms": self.now, "revision": 1}, self.now)
        fence = self.start(run, "preflight", "a" * 64)
        self.finish(run, fence, "a" * 64, "b" * 64)
        fence = self.start(run, "source_manifest", "a" * 64)
        self.store.freeze_source(self.scope, run_id, now_unix_ms=self.now, fence=fence)
        payload = original.XingshiFormalPreparePayload.model_validate(self.store.prepare_payload(self.scope, run_id))
        response = original.prepare_formal_source(None, self.artifacts, payload)
        binding = self.store.bind_source_receipt(self.scope, run_id, response, now_unix_ms=self.now, fence=fence)
        self.barrier(run, fence, "source_frozen", {"source_kind": binding["source_kind"]})
        source_hash = self.store.get_run(self.scope, run_id)["source_manifest_sha256"]
        self.finish(run, fence, "a" * 64, source_hash)
        envelope = {"schema_version": 1, "proposal_mode": "task_bound_direct", "run_id": run_id,
            "step_id": steps[2]["step_id"], "source_manifest_sha256": source_hash,
            **{key: arrays.get(key, []) for key in ("events", "cognitions", "cognition_revisions",
                "relationships", "temporary_knowledge", "organizations", "organization_memberships", "journals")},
            "self_reflection": None}
        fence = self.start(run, self.steps[kind], source_hash)
        registered = self.store.bind_execution(self.scope, {"formal_run_id": run_id, "job_id": job_id,
            "step_id": fence["step_id"], "attempt": fence["attempt"], "beichen_run_id": "LABELLED-bound-" + run_id,
            "input_sha256": sha_parts("fixture-submit", run_id), "source_manifest_sha256": source_hash,
            "reading_view_sha256": sha_parts("fixture-view", run_id), "root_event_id": "LABELLED-event-" + run_id,
            "session_id": "LABELLED-session-" + run_id, "auth_generation": self.scope.auth_generation,
            "created_at_unix_ms": self.now})
        batch = self.store.stage_proposal(self.scope, run_id, envelope)
        output_hash = self.store._hash({"fixture_proposal_sha256": batch["output_sha256"]})
        self.finish(run, fence, source_hash, output_hash, registered["beichen_run_id"])
        node = {"run_id": run_id, "source_manifest_sha256": source_hash, "parent_step_id": fence["step_id"],
            "parent_output_sha256": output_hash, "batches": [batch]}
        aggregate = self.store._hash(sorted([[fence["step_id"], output_hash, "", ""],
            [fence["step_id"], output_hash, envelope["step_id"], batch["output_sha256"]]]))
        fence = self.start(run, "contribution_commit", aggregate)
        receipt = self.store.commit_staged(self.scope, run_id, fence["step_id"], [node], now_unix_ms=self.now, fence=fence)
        require(receipt is not None, "six_chain_empty_commit")
        self.barrier(run, fence, "proposal_validated", {"proposal_count": sum(len(value) for value in arrays.values()),
            "aggregate_sha256": aggregate})
        self.barrier(run, fence, "commit_applied", {"commit_ids": [receipt["commit_id"]]})
        if kind in ("monthly_journal", "yearly_journal"):
            self.barrier(run, fence, "weekly_runs_complete" if kind == "monthly_journal" else "december_monthly_complete",
                {"manual_optional_lower_journals": True})
        self.finish(run, fence, aggregate, receipt["commit_sha256"])
        fence = self.start(run, "finalize", aggregate)
        self.store.finalize_run(self.scope, run_id, "completed", {"fixture": "LABELLED-storage-contract-only"},
            now_unix_ms=self.now, fence=fence)
        self.store.jobs.complete_step(self.scope, job_id, "LABELLED-storage-worker", self.now,
            {"completed_units": 1, "total_units": 1})


def seed_six_chains(host, report):
    from core.beichen_hub.xingshi_graph import formal_analysis as original
    h = StorageFixture(host)
    ref = host.memory.query_formal_memory_context(host.scope)["records"][0]["canonical_memory_id"]
    report["stage"] = "seed_six_chain_daily_event"
    h.execute("daily_event", "2026-08-27", events=[{"summary": "LABELLED retained event", "score": 75, "source_refs": [ref]}])
    cognition = {"cognition_id": "retention-cognition", "content": "LABELLED retained cognition", "score": 80, "tags": ["retention"]}
    revision = {"candidate_id": "retention-candidate", "revision_id": "retention-revision", "new_cognition": cognition,
        "all_old_refs": [], "model_judgment": "LABELLED typed storage fixture", "operations": [{
            "operation_id": "retention-create", "kind": "create", "old_cognition_ids": [], "note": "Not model-quality evidence"}]}
    report["stage"] = "seed_six_chain_cognition_and_temporary_knowledge"
    h.execute("daily_cognition_and_temporary_knowledge", "2026-08-27",
        cognitions=[{"payload": cognition, "source_refs": [ref]}], cognition_revisions=[revision],
        temporary_knowledge=[{"knowledge_id": "retention-knowledge", "content": "LABELLED retained knowledge", "source_refs": [ref]}])
    report["stage"] = "seed_six_chain_relationship_and_organization"
    h.execute("daily_relationship_and_organization", "2026-08-27", relationships=[{
        "candidate_id": "retention-person", "objective_identity_attributes": {},
        "channel_identity_index": {"retention-account": "retention-human"}, "objective_relationships": [],
        "subjective_relationships": [], "subjective_affinity": 0, "knowledge_and_experiences": [],
        "long_term_summary": "LABELLED retained person", "occurred_week": "2026-W35", "source_refs": [ref]}],
        organizations=[{"organization_id": "retention-group", "organization_kind": "group",
            "title": "LABELLED retained organization", "source_refs": [ref]}],
        organization_memberships=[{"organization_id": "retention-group", "operation": "upsert",
            "person_channel_identity": {"key": "retention-account", "value": "retention-human"},
            "relation_label": "member", "source_refs": [ref]}])
    for kind, period in (("weekly_journal", "2026-W35"), ("monthly_journal", "2026-08"), ("yearly_journal", "2026")):
        report["stage"] = "seed_six_chain_" + kind
        journal_kind, identifier, start, end = original._expected_journal_binding(original.XingshiFormalTaskKind(kind), period)
        h.execute(kind, period, journals=[{"kind": journal_kind, "journal_id": identifier,
            "title": "LABELLED retained journal", "content": "LABELLED typed storage fixture",
            "period_start": start, "period_end": end, "source_refs": [ref]}])


def conversation(owner, text, session, waiting=False):
    run_id = owner.submit(text, session)["run_id"]
    deadline, final_seen = time.monotonic() + 90, False
    while time.monotonic() < deadline:
        polled = owner.poll()
        for delivery in polled["deliveries"]:
            final_seen |= delivery["response"]["run_id"] == run_id and delivery["response"]["kind"] == "final"
            owner.ack(delivery["response_id"], delivery["consumer_id"], delivery["lease_id"])
        state = owner.app.runtime.get_run(run_id)
        require(state.status.value not in {"failed", "cancelled", "timed_out"}, "conversation_failed")
        if state.status.value == ("waiting_for_input" if waiting else "completed") and (waiting or final_seen):
            return run_id
        time.sleep(0.05)
    raise AssertionError("upgrade_probe.conversation_timeout")


def seed_persona_notes(owner, host, report):
    from core.beichen_hub.contracts.work_mode import (CapabilitySwitches, PersonaAppearance,
        WorkModeDefinition, WorkModeSelectionSource)
    report["stage"] = "seed_persona_work_modes_and_history"
    store = owner.app.persona_store
    current, revision = store.snapshot_with_static_revision()
    store.replace_governed_static_state(current.model_copy(update={
        "personality": "LABELLED retained complete personality",
        "appearance": PersonaAppearance(ai_name="LABELLED retained name", avatar_data_url="data:image/png;base64,cmV0YWluZWQ="),
        "work_modes": [value.model_copy(update={"title": "LABELLED retained daily mode", "prompt": "LABELLED retained mode prompt"})
            for value in current.work_modes]}), expected_base_revision=revision)
    store.upsert_work_mode(WorkModeDefinition(mode_id=2, title="LABELLED retained focus mode", prompt="LABELLED second mode",
        tools=CapabilitySwitches(default_enabled=False, overrides={"retained.tool": True}),
        plugins=CapabilitySwitches(overrides={"retained.plugin": False}),
        skills=CapabilitySwitches(default_enabled=False, overrides={"retained.skill": True})))
    for session, mode in (("LABELLED-mode-A", 2), ("LABELLED-mode-B", 1)):
        store.switch_work_mode(session, mode, source=WorkModeSelectionSource.USER_ACTION)
    report["stage"] = "seed_notebook_active_notes"
    notes = owner.app.xingshi_graph.notebook_v3_repository
    for field in ("current_inner_state", "ideas_and_wishes", "temporary_memo"):
        notes.set_active_note(field, content="LABELLED retained notebook " + field, expected_revision=0,
            modified_by=host.governance.status()["person_id"])


def snapshot(owner, host, catalog, planning, planning_item_id, run_ids, candidate, old_tables=None, *, include_native_closure=False):
    from xingshi_business_contracts import DATASETS
    store = host.ensure_business()
    persona = owner.app.persona_store
    rows = {}
    with host.database.transaction(write=False) as db:
        for table in STABLE_TABLES:
            available = [row[1] for row in db.execute('PRAGMA table_info("' + table + '")')]
            columns = available if old_tables is None else old_tables[table]["columns"]
            require(bool(columns), "stable_table_missing")
            require(set(columns) <= set(available), "stable_column_removed")
            selected = ",".join('"' + column.replace('"', '""') + '"' for column in columns)
            records = [list(row) for row in db.execute('SELECT ' + selected + ' FROM "' + table + '"')]
            if old_tables is not None and table == "xingshi_schema_versions":
                # New components are additive; every old component and version must remain exact.
                old_components = {row[0] for row in old_tables[table]["rows"]}
                records = [row for row in records if row[0] in old_components]
            rows[table] = {"columns": columns, "rows": sorted(records, key=encoded)}
    runs = {}
    for run_id in run_ids:
        record = owner.app.runtime.get_run_record(run_id)
        runs[run_id] = retained_run_projection(record,
            [item.response.model_dump(mode="json") for item in owner.app.runtime.inspect_run_responses(run_id)],
            include_native_closure=include_native_closure)
    return {"persona": persona.snapshot().model_dump(mode="json"),
        "retention_marker": (owner.root / ".user-data-retention.json").read_bytes().hex(),
        "persona_bytes": (owner.root / "runtime_state/beichen_hub/beichen_persona.json").read_bytes().hex(),
        "persona_history": {path.name: path.read_bytes().hex() for path in persona.governed_history_paths() if path.exists()},
        "notebook": [field.to_dict() for field in owner.app.xingshi_graph.notebook_v3_repository.read_active_notes()],
        "datasets": {name: store.query(host.scope, name) for name in DATASETS}, "stable_tables": rows,
        "formal_memory": host.memory.query_formal_memory_context(host.scope, limit=50),
        "m01_watermark": host.memory.formal_memory_m01_watermark(host.scope),
        "producer_high_watermark": owner.app.experience_journal.page(cursor=0, limit=50).high_watermark,
        "runs": runs, "channels": catalog.snapshot(),
        "planning": planning.invoke(host.scope, "planning.item.get", {"item_id": planning_item_id}),
        "sequence_candidate": {path.relative_to(candidate).as_posix(): path.read_bytes().hex()
            for path in sorted(candidate.rglob("*")) if path.is_file()}}


def export_test_channel_json(nonce, directory, product_root, install_json, identity_store, channel_store):
    """Bounded native catalog export; no Beichen owner, run replay or memory audit."""
    report = {"passed": False, "mode": "export_test_channel", "stage": "validate_export_binding",
        "evidence": {"mock_model_requests": 0, "blocked_network_attempts": 0},
        "catalog_snapshot_query_only": True, "identity_unlock_may_update_authentication_state": True,
        "owner_reopen_may_initialize_storage": True, "explicit_catalog_mutations": 0,
        "credential_material_exported": False, "explicit_credential_resolution_or_replacement": False,
        "paid_provider_or_model_invoked": False, "retention_suite_executed": False}
    identity = host = catalog = None
    guard = ExitStack()
    try:
        directory, root, install = Path(directory), Path(product_root), json.loads(install_json)
        baseline = json.loads((directory / "baseline.json").read_text())
        require(nonce == baseline["nonce"] == ACTIVE_USE_CAPTURE["fixture_nonce"], "active_catalog_export_nonce")
        require(all(baseline["install"][key] == install[key] for key in ("uid", "files_dir", "signing_sha256")),
            "active_catalog_export_same_install")
        anchor = load_active_use_capture(baseline, install)
        modules = {}
        for name in ("mobile_identity", "mobile_formal_host", "mobile_channel_catalog", "mobile_channel_vault"):
            source = str(importlib.import_module(name).__file__)
            require("chaquopy" in source and "instrumentation-upgrade-retention" not in source, "target_source_required")
            modules[name] = source
        report["target_modules"] = modules
        from mobile_identity import MobileIdentityHost
        from mobile_formal_host import MobileFormalHost
        from mobile_channel_catalog import MobileChannelCatalog
        from mobile_channel_vault import AndroidChannelCredentialVault
        guard.enter_context(offline_transport("verify", report["evidence"]))
        report["stage"] = "unlock_existing_synthetic_identity"
        identity = MobileIdentityHost(root / "identity", identity_store)
        status = identity.unlock(ACCOUNT, PASSWORD)
        require(status["authenticated"] is True, "password_unlock_failed")
        stable = {key: status[key] for key in ("formal_person_id", "workspace_database_key",
            "native_principal_id", "device_id", "identity_directory")}
        require(stable == baseline["identity"], "identity_changed")
        domain = Path(status["identity_directory"]) / "mobile_runtime"
        require(domain.is_dir(), "active_catalog_export_existing_domain_required")
        report["stage"] = "open_existing_native_catalog"
        host = MobileFormalHost(domain, identity, canonical_port=identity.canonical_port, timezone_name="Asia/Hong_Kong")
        catalog = MobileChannelCatalog(domain, formal_host=host, credential_vault=AndroidChannelCredentialVault(channel_store))
        snapshot = catalog.snapshot()
        require(snapshot["vault_available"] is True and snapshot["vault_cleanup_pending"] == 0,
            "active_catalog_export_protected_store_not_ready")
        locator = test_channel_locator(catalog)
        manifest = make_test_channel_manifest(snapshot, locator, nonce=nonce, install=install,
            identity_sha256=digest(stable), anchor=anchor)
        report["stage"] = "validate_exported_test_channel_scope"
        proof = verify_active_catalog(baseline["snapshot"], {"channels": snapshot}, anchor,
            test_manifest=manifest, protected_locator=locator)
        require(report["evidence"] == {"mock_model_requests": 0, "blocked_network_attempts": 0},
            "active_catalog_export_network_or_model")
        report.update(passed=True, stage="complete", test_channel_manifest=manifest, channel_scope_proof=proof,
            protected_credential_access="original_catalog_keystore_restore_only_no_probe_secret_resolution")
    except BaseException as error:
        message = str(error)
        report.update(error_type=type(error).__name__, error=message if message.startswith("upgrade_probe.")
            and len(message) < 200 else "upgrade_probe.export_failure_details_redacted")
    finally:
        errors = []
        for value in (catalog, host, identity):
            if value is not None:
                try:
                    value.close()
                except BaseException as error:
                    errors.append(type(error).__name__)
        if errors:
            report.update(passed=False, cleanup_errors=errors)
        guard.close()
        report["network_guard_held_through_cleanup"] = True
    return encoded(report)


def check_alignment_self(host, install, *, bootstrap_only=False):
    pid, key = SELF_PID, SELF_KEY
    domain, endpoint, account = SELF_CHANNEL
    workspace = host.cognition_scope.workspace_id
    segments = [segment.encode("utf-8") for segment in ("beichen.relationship-self.v1", workspace)]
    ref = hashlib.sha256(b"".join(len(part).to_bytes(8, "big") + part for part in segments)).hexdigest()
    with host.database.transaction(write=False) as db:
        row = db.execute("SELECT record_json FROM relationship_records WHERE workspace_id=? AND record_id=?",
                         (workspace, pid)).fetchone()
        registration = db.execute("SELECT identity_kind,lifecycle_status,created_at_unix_ms,tombstoned_at_unix_ms "
                                  "FROM relationship_person_identity_registry WHERE workspace_id=? AND person_id=?",
                                  (workspace, pid)).fetchone()
        binding = db.execute("SELECT account_value,record_id,person_id FROM relationship_account_bindings "
                             "WHERE workspace_id=? AND account_key=?", (workspace, key)).fetchone()
        if bootstrap_only:
            from xingshi_self_identity import read_self_identity
            initial_changes = db.total_changes
            authoritative = read_self_identity(db, workspace)
            ledger = db.execute("SELECT operation,row_json,changed_at_unix_ms FROM backup_change_ledger "
                "WHERE workspace_id=? AND table_name='relationship_records' AND row_key=? LIMIT 2",
                (workspace, pid)).fetchall()
            require(db.total_changes == initial_changes, "self_upgrade_wrote_database")
    if install["version_code"] < 80:
        require(row is None and registration is None and binding is None, "old_install_has_unexpected_self")
        return {"present": False}
    from core.beichen_hub.governance.contracts import STRANGER_GROUP_ID
    require(row is not None and registration is not None and binding is not None, "self_initialization_missing")
    record = json.loads(row["record_json"])
    require(record["workspace_id"] == workspace and record["record_id"] == record["person_id"] == pid,
            "self_record_identity")
    require(record["creation_provenance_kind"] == record["occurred_week"] == "system_bootstrap" and
            record["creation_bootstrap_ref"] == ref and record["source_refs"] == ["system_bootstrap:" + ref],
            "self_bootstrap_reference")
    require(record["permission_group_id"] == STRANGER_GROUP_ID and record["person_relationships"] == [] and
            record["temporary_notes"] == "\u6211\u81ea\u5df1", "self_not_ordinary_actor")
    require(record["objective_identity_attributes"] == {"display_name": host.app.hub_settings.load_appearance()["ai_name"]},
            "self_settings_name")
    require(tuple(binding) == (account, pid, pid) and record["channel_identity_index"][key] == account,
            "self_exact_channel_binding")
    require(tuple(registration)[:2] == ("current", "active") and registration["tombstoned_at_unix_ms"] is None and
            registration["created_at_unix_ms"] > 0, "self_active_registration")
    with host.identity.authenticated_operation():
        resolved = host._current_self_projection({"ingress_domain": domain,
            "stable_endpoint": endpoint, "channel_account_id": account})
    require(resolved["status"] == "resolved" and resolved["person_id"] == resolved["record_id"] == pid and
            resolved["permission_group_id"] == STRANGER_GROUP_ID and host.governance.status()["person_id"] != pid and
            host.governance.resolve_identity(domain, endpoint, account) == {"status": "unresolved"} and
            host.governance.authorize_current(pid, "workspace.write")["allowed"] is False,
            "self_resolution_not_human_authority")
    if bootstrap_only:
        issued = registration["created_at_unix_ms"]
        groups = {domain + ":" + endpoint: {"account_ids": [{"account_id": account,
            "account_key": key, "ingress_domain": domain, "stable_endpoint": endpoint}],
            "nicknames": [], "attributes": {}}}
        require(authoritative is not None and authoritative.record == record and authoritative.issued_at == issued
            and record["channel_identities"] == groups and record["channel_identity_index"] == {key: account}
            and record["created_at_unix_ms"] == record["updated_at_unix_ms"] == record["revision"] == issued
            and [tuple(row) for row in ledger] == [("insert", row["record_json"], issued)],
            "self_upgrade_not_initial_bootstrap")
    return {"present": True, "fixed_pid": True, "exact_binding": True, "bootstrap_workspace_verified": True,
            "standard_resolution_non_human": True, "settings_name_matches": True,
            "issuance_time": registration["created_at_unix_ms"],
            "revision": record["revision"], **({"record_sha256": digest(record)} if bootstrap_only else {})}


def run_probe_json(mode, nonce, directory, product_root, install_json, identity_store, channel_store,
        test_channel_manifest_sha256="", beichen_alignment_self=False):
    report = {"passed": False, "mode": mode, "stage": "target_imports", "evidence": {
        "mock_model_requests": 0, "blocked_network_attempts": 0}, "unsupported": [
            "journal_component_IndexedDB_cache", "SAF_persisted_URI_grants_not_exercised_by_this_synthetic_fixture", "external_paid_providers",
            "full_MainActivity_cold_start_and_native_process_admission", "sequence_activation_and_execution"]}
    identity = host = owner = catalog = planning = None
    network_guard = ExitStack()
    try:
        root, directory = Path(product_root), Path(directory)
        install = json.loads(install_json)
        baseline_path = directory / "baseline.json"
        baseline = None if mode == "seed" else json.loads(baseline_path.read_text())
        require(not test_channel_manifest_sha256 or mode == "verify", "active_catalog_test_manifest_verify_only")
        test_manifest = (load_test_channel_manifest(directory, test_channel_manifest_sha256, baseline, install)
            if test_channel_manifest_sha256 else None)
        if test_manifest is not None:
            report["external_test_channel_manifest"] = {"path": str(TEST_CHANNEL_MANIFEST_PATH),
                "file_sha256": test_channel_manifest_sha256, "bundled_with_production": False}
        if baseline is not None:
            require(baseline["nonce"] == nonce, "nonce_mismatch")
            for key in ("uid", "files_dir", "signing_sha256"):
                require(baseline["install"][key] == install[key], "same_install_" + key)
            require(baseline["install"]["process_id"] != install["process_id"], "new_process_required")
        contract = sequence_contract(mode, install, baseline)
        sequence_fixture = PublishedOutputFixture() if contract and mode == "seed" else None
        retained_sequence = None if baseline is None else baseline.get("enabled_private_sequence")
        modules = {}
        target_names = ("mobile_identity", "mobile_formal_host", "mobile_owner", "mobile_channel_catalog",
            "mobile_planning", "xingshi_sqlite", "core.beichen_hub.application", "pydantic_core")
        if contract:
            target_names += ("mobile_sequence_authoring", "mobile_sequence_activation", "mobile_sequence_sandbox")
            report["unsupported"].remove("sequence_activation_and_execution")
            report["unsupported"].append("sequence_business_execution_not_exercised_by_output_publication")
        for name in target_names:
            module = importlib.import_module(name)
            source = str(module.__file__)
            require("chaquopy" in source and "instrumentation-upgrade-retention" not in source, "target_source_required")
            modules[name] = source
        report["target_modules"] = modules
        require(all("instrumentation-upgrade-retention" not in str(path) for path in sys.path), "test_code_shadowing")
        from mobile_identity import MobileIdentityHost
        from mobile_formal_host import MobileFormalHost
        from mobile_owner import MobileBeichenOwner
        from mobile_channel_catalog import MobileChannelCatalog
        from mobile_channel_vault import AndroidChannelCredentialVault
        from mobile_planning import MobilePlanningService
        report["stage"] = "identity"
        identity = MobileIdentityHost(root / "identity", identity_store)
        if mode == "seed":
            pending = identity.create(ACCOUNT, "LABELLED synthetic upgrade user", PASSWORD, "LABELLED isolated AVD")
            created = identity.confirm_backup(pending["formal_person_id"])
            identity.lock()
            status = identity.unlock(ACCOUNT, PASSWORD)
            require(status["formal_person_id"] == created["formal_person_id"], "seed_password_identity_changed")
        else:
            status = identity.unlock(ACCOUNT, PASSWORD)
        require(status["authenticated"] is True, "password_unlock_failed")
        stable_identity = {key: status[key] for key in ("formal_person_id", "workspace_database_key",
            "native_principal_id", "device_id", "identity_directory")}
        if baseline:
            require(stable_identity == baseline["identity"], "identity_changed")
        domain = Path(status["identity_directory"]) / "mobile_runtime"
        domain.mkdir(parents=True, exist_ok=True)
        report["stage"] = "original_owners"
        network_guard.enter_context(offline_transport(mode, report["evidence"], sequence_fixture=sequence_fixture))
        try:
            host = MobileFormalHost(domain, identity, canonical_port=identity.canonical_port, timezone_name="Asia/Hong_Kong")
            owner = MobileBeichenOwner(domain, CONFIG, formal_host=host)
            owner.start()
            require(owner.status()["listeners"] == [], "unexpected_listener")
            if beichen_alignment_self:
                report["beichen_alignment_self"] = check_alignment_self(host, install)
            report["stage"] = "open_channel_catalog"
            catalog = MobileChannelCatalog(domain, formal_host=host, credential_vault=AndroidChannelCredentialVault(channel_store))
            native = str(Path(identity_store.nativeLibraryPath()).parent / "libyichen_planning_domain.so")
            report["stage"] = "open_planning"
            planning = MobilePlanningService(domain / "planning.sqlite3", host.scope, host.governance.authorize,
                native_library_path=native)
            if mode == "seed":
                report["stage"] = "seed_original_producer"
                from core.beichen_hub.contracts import common as clock
                original_datetime = clock.datetime
                class HistoricalDateTime(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        value = datetime(2026, 8, 27, 12, tzinfo=timezone.utc)
                        return value.astimezone(tz) if tz is not None else value.replace(tzinfo=None)
                try:
                    clock.datetime = HistoricalDateTime
                    completed_run = conversation(owner, "LABELLED retained input: stable methods and known group.", "LABELLED-retained-chat")
                finally:
                    clock.datetime = original_datetime
                host.catch_up()
                report["stage"] = "seed_six_chain_typed_storage"
                seed_six_chains(host, report)
                seed_persona_notes(owner, host, report)
                report["stage"] = "seed_channel_catalog_and_keystore_credential"
                catalog.apply({"schema_version": "2.0", "operation": "llm.management.providers.apply",
                    "caller_idempotency_key": "LABELLED-old-retained-channel", "expected_revision": catalog.snapshot()["catalog_revision"],
                    "mutation": {"mutation_kind": "put_channel", "credential_action": "set", "expected_credential_generation": 0,
                        "credential_value": CHANNEL_KEY, "channel": {"channel_id": "LABELLED-retained-channel",
                            "provider_id": "openai", "adapter": "openai", "channel_role": "chat",
                            "base_url": "https://retention.invalid/v1", "enabled": True, "auth_kind": "bearer",
                            "models": [{"model_id": "LABELLED-model", "provider_model": "LABELLED-physical",
                                "operations": ["chat"], "capabilities": ["tool_calling"]}]}}}, remember_credential=True)
                report["stage"] = "seed_planning_user_task"
                planning_item_id = planning.invoke(host.scope, "planning.task.create", {
                    "mutation_id": "LABELLED-old-retained-plan", "title": "LABELLED retained planning task",
                    "body": "LABELLED retained task body", "notes": "LABELLED retained notes", "parent_task_id": None,
                    "task_date": None})["receipt"]["item"]["item_id"]
                from core.beichen_hub.contracts import AbilityProtocol, ProtocolNode, ProtocolNodeType
                report["stage"] = "seed_sequence_inert_user_candidate"
                _, candidate = owner.app.sequence_package_store.save_candidate(AbilityProtocol(
                    protocol_id="test.android.retention.candidate", protocol_name="LABELLED inert retained candidate", version="1.0.0",
                    description="LABELLED synthetic user material, never published or executed", entry_node="out",
                    nodes=[ProtocolNode(node_id="out", node_type=ProtocolNodeType.OUTPUT, title="LABELLED output")]))
                if contract:
                    report["stage"] = "seed_original_published_enabled_private_output"
                    retained_sequence = seed_enabled_sequence(owner, sequence_fixture)
                report["stage"] = "seed_unfinished_chat_input"
                pending_run = conversation(owner, "LABELLED-unfinished-input: ask before continuing", "LABELLED-pending-chat", waiting=True)
                run_ids = [completed_run, pending_run] + ([retained_sequence["run_id"]] if contract else [])
                host.catch_up()
            else:
                run_ids = baseline["run_ids"]
                candidate = domain / baseline["candidate_relative"]
                planning_item_id = baseline["planning_item_id"]
                # A waiting user decision must not trigger automatic model work after process/APK replacement.
                time.sleep(1)
            report["stage"] = "capture_and_compare"
            current = snapshot(owner, host, catalog, planning, planning_item_id, run_ids, candidate,
                None if baseline is None else baseline["snapshot"]["stable_tables"], include_native_closure=mode == "verify")
            if contract and mode == "seed":
                require(isinstance(retained_sequence, dict), "sequence_baseline_missing")
                current["enabled_private_sequence"] = enabled_sequence_snapshot(owner, retained_sequence)
            if baseline:
                verify_retention_with_diagnostics(owner, host, catalog, baseline, current, install, directory,
                    retained_sequence, contract, report, test_channel_manifest=test_manifest)
            else:
                require(all(value["records"] for value in current["datasets"].values()), "empty_dataset")
                require(current["m01_watermark"] == current["producer_high_watermark"] > 0, "m01_producer_mismatch")
                credential = current["channels"]["channels"][0]["credential"]
                require(credential["remembered"] and credential["storage"] == "android_keystore"
                    and credential["credential_present"] and credential["restore_error"] is None, "channel_key_not_restored")
                require(catalog._secrets["LABELLED-retained-channel"][1].get_secret_value() == CHANNEL_KEY, "channel_secret_changed")
                require(not baseline_path.exists(), "baseline_exists")
                with baseline_path.open("x", encoding="utf-8") as output:
                    json.dump({"nonce": nonce, "install": install, "identity": stable_identity,
                        "sequence_contract": contract, "enabled_private_sequence": retained_sequence,
                        "run_ids": run_ids, "planning_item_id": planning_item_id,
                        "candidate_relative": candidate.relative_to(domain).as_posix(), "snapshot": current}, output,
                        ensure_ascii=False, sort_keys=True)
            report.update({"identity_stable_ids_sha256": digest(stable_identity), "password_unlock": True,
                "identity_keystore": json.loads(str(identity_store.protectionInfo())),
                "channel_keystore": json.loads(str(channel_store.protectionInfo())),
                "snapshot_sha256": digest(current), "exact_categories": report.get("exact_categories", list(current)),
                "dataset_record_counts": {key: len(value["records"]) for key, value in current["datasets"].items()},
                "m01_watermark": current["m01_watermark"], "completed_chat_runs": len(run_ids) - 1, "unfinished_chat_runs": 1,
                "formal_memory_record_count": len(current["formal_memory"]["records"]),
                "unfinished_state": current["runs"][run_ids[1]]["state"]["status"],
                "channel_credential_restored_exact": mode == "verify", "channel_credential_seeded": mode == "seed",
                "startup_entry": "direct_original_owner_not_MainActivity_cold_start",
                "typed_six_chain_only_not_model_quality": True, "target_native_library": identity.library_path})
            if contract:
                value = current["enabled_private_sequence"]
                report["enabled_private_sequence"] = {"contract": contract, "passed": True,
                    "protocol_id": retained_sequence["protocol_id"], "version": retained_sequence["version"],
                    "definition_hash": value["definition_hash"], "package_hash": value["package_hash"],
                    "authoring_run_id": retained_sequence["run_id"], "published": True, "enabled": True,
                    "discoverable": True, "exact_pin_and_material_retained": mode == "verify",
                    "snapshot_sha256": digest(value), "authority": "authenticated_beichen_run",
                    "checker": "android_installed_composition_preflight_v1", "test_scope": "installed_node_contracts",
                    "business_execution": "not_run", "old_framework_pins_resolved": [
                        {key: pin[key] for key in ("protocol_id", "version", "definition_hash")}
                        for pin in retained_sequence["old_framework_pins"]],
                    "current_builtin_versions": {pin["protocol_id"]: owner.app.sequence_protocols.get(pin["protocol_id"]).version
                        for pin in retained_sequence["old_framework_pins"]},
                    "no_model_replay_verified": mode == "verify", "restored_grants": False}
            require(report["identity_keystore"]["available"] and report["channel_keystore"]["available"],
                "keystore_provider_unavailable")
            require(report["evidence"]["blocked_network_attempts"] == 0, "network_attempt_detected")
        finally:
            report["network_guard_held_through_cleanup"] = True
        report["stage"] = "cleanup"
        planning.close(); planning = None
        catalog.close(); catalog = None
        owner.stop(); owner = None
        host.close(); host = None
        identity.close(); identity = None
        report.update(passed=True, stage="complete", cleanup="original_owners_closed")
    except BaseException as error:
        report["error_type"] = type(error).__name__
        for field in ("code", "name"):
            value = getattr(error, field, None)
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{1,159}", value):
                report["error_" + field] = value
        message = str(error)
        report["error"] = message if message.startswith("upgrade_probe.") and len(message) < 200 else "upgrade_probe.failure_details_redacted"
    finally:
        errors = []
        for value, method in ((planning, "close"), (catalog, "close"), (owner, "stop"), (host, "close"), (identity, "close")):
            if value is not None:
                try:
                    getattr(value, method)()
                except BaseException as error:
                    errors.append(type(error).__name__)
        if errors:
            report.update(passed=False, cleanup_errors=errors)
        network_guard.close()
    return encoded(report)
