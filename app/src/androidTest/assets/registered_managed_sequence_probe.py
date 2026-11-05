"""Registered MCP/Skill evidence through the independent Beichen owners.

Native management configures only the explicitly approved synthetic MCP route.
The real model writes Skill content and every graph byte through original tools.
No Workbench TaskPort, provider registration, terminal ACK or scripted reply exists.
"""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from core.beichen_hub.authz import BeichenAuthorizationCapabilityPolicy
from core.beichen_hub.contracts import AbilityProtocol, ProtocolNodeType, sequence_canonical_hash
from mobile_beichen_tool_authoring import MobileBeichenToolAuthoringAuthorizationPolicy
from mobile_device_read_tools import MobileDeviceReadAuthorizationPolicy
from mobile_sequence_authoring import MobileSequenceAuthoringAuthorizationPolicy
from mobile_sequence_llm import MobileBeichenSequenceLlmOwner
from mobile_sequence_managed_nodes import MobileManagedMcpHost
from mobile_sequence_nodes import TrustedNodePin
from registered_sequence_probe import (
    RegisteredSequenceProbe, _CANDIDATE_WRITES, _LIFECYCLE, _READ_TOOLS, _STAGES,
    _definition, authoring_stages, original_tools, top_tools,
)


_INPUT = {"type": "object", "properties": {"left": {"type": "integer"}, "right": {"type": "integer"}},
    "required": ["left", "right"], "additionalProperties": False}
_OUTPUT = {"type": "object", "properties": {"sum": {"type": "integer"}}, "required": ["sum"], "additionalProperties": False}


def fixture_input(raw):
    value = json.loads(raw)
    if not isinstance(value, dict) or set(value) != {"endpoint", "bearer", "destination_confirmed"}:
        raise ValueError("managed_fixture_input_invalid")
    parsed = urlsplit(value["endpoint"])
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or parsed.path != "/mcp"
            or parsed.port is None or not 1024 <= parsed.port <= 65535
            or value["endpoint"] != "http://127.0.0.1:" + str(parsed.port) + "/mcp"
            or value["destination_confirmed"] is not True or not isinstance(value["bearer"], str)
            or not re.fullmatch(r"managed-fixture-[a-f0-9]{32}", value["bearer"])):
        raise ValueError("managed_explicit_loopback_fixture_required")
    return value


class RegisteredManagedSequenceProbe(RegisteredSequenceProbe):
    def __init__(self, bridge, namespace):
        super().__init__(bridge, namespace)
        self.phase, self.fixture, self.graph = "new", None, None
        self.layers, self.diagnostics, self.owned_entries = {}, [], []
        self.request_sequence, self.cleaned = 0, False
        self.business_verified_run_ids = set()

    def _native(self, operation, payload):
        result = json.loads(self.bridge.component_invoke("sequence", "managed." + operation,
            json.dumps(payload, ensure_ascii=True, allow_nan=False)))
        error = result.get("_host_error")
        if error is not None:
            self.diagnostics.append({"stage": operation, "code": error.get("code"),
                "outcome_unknown": error.get("outcome_unknown") is True, "automatic_retry": False})
            self.state["guard"].no_live = True
            self.check(False, "managed_native_request_failed_no_retry")
        return result

    def _save(self, operation, **fields):
        snapshot = self._native("snapshot", {})
        self.request_sequence += 1
        return self._native("save", {"operation": operation, "expected_revision": snapshot["revision"],
            "request_id": "r" + self.state["token"].replace("-", "") + "_" + str(self.request_sequence), **fields})

    def prepare(self, raw):
        self.check(self.phase == "new", "managed_prepare_order_invalid")
        self.fixture = fixture_input(raw)
        self._prepare_catalog(_definition("android.acceptance.managed.r" + self.state["token"].replace("-", "")))
        owner, _host, _sandbox, guard = self._entry()
        self.check(callable(getattr(guard, "bind_fixture", None)), "managed_split_transport_guard_required")
        token = self.state["token"].replace("-", "")
        self.server_id, self.skill_id = "probe_mcp_" + token[:24], "probe_skill_" + token[:24]
        self.entry_mcp, self.entry_skill = "android:mcp:" + self.server_id, "android:skill:" + self.skill_id
        before = self._native("snapshot", {})
        self.check(not any(item["entry_ref"] in {self.entry_mcp, self.entry_skill} for item in before["entries"]),
            "managed_test_entry_collision")
        self.before_entries = {item["entry_ref"]: item for item in before["entries"]}
        guard.bind_fixture(self.fixture)
        discovered = self._native("discover", dict(self.fixture))
        self.check(discovered.get("registered") is False and discovered.get("credential_stored") is False
            and discovered.get("enabled") is False and len(discovered.get("tools", [])) == 1,
            "managed_discovery_must_not_register")
        tool = discovered["tools"][0]
        self.check(tool["name"] == "public_sum" and set(tool["input_schema"]["properties"]) == {"left", "right"}
            and tool.get("output_schema", {}).get("properties", {}).get("sum", {}).get("type") == "integer",
            "managed_official_fixture_schema_changed")
        saved = self._save("mcp.put", server_id=self.server_id, display_name="Registered synthetic sum",
            endpoint=self.fixture["endpoint"], tools=[{**tool, "timeout_ms": 30000}], enabled=False,
            credential_ref="credential:android:mcp:" + self.server_id, max_result_bytes=16384)
        self.owned_entries.append(self.entry_mcp)
        self.check(next(item for item in saved["entries"] if item["entry_ref"] == self.entry_mcp)["desired_enabled"] is False,
            "managed_new_mcp_must_start_disabled")
        self._save("set_enabled", entry_ref=self.entry_mcp, enabled=True)
        self.old_owner, self.saved_settings, self.phase = owner, owner.sequence_managed_settings, "mcp_saved"
        return {"native_management": True, "destination_confirmed": True, "endpoint": self.fixture["endpoint"],
            "new_entry_refs": list(self.owned_entries), "discovery_registered": False, "credential_stored": False,
            "restart_required": True, "synthetic_fixture_only": True, "model_requests": guard.count}

    def after_mcp_reconnect(self):
        self.check(self.phase == "mcp_saved", "managed_mcp_restart_order_invalid")
        host = self.scope(self.bridge)
        pin = tuple(getattr(host.scope, key) for key in ("workspace_id", "person_id", "auth_session_id", "auth_generation"))
        self.check(self.owner is None and self.bound_run is None and host is not self.host
            and pin == self.scope_pin and host.database.path.parent.resolve() == self.root
            and Path(self.state["root"]).resolve() == self.root and self.state["token"] == self.token
            and self.state["guard"] is self.guard, "managed_reconnect_scope_changed")
        self.check(self.old_owner.formal_host is self.host
            and self.saved_settings is self.old_owner.sequence_managed_settings
            and self.old_owner._started is False and self.old_owner._configuration_active is False
            and not self.old_owner._close_failed and not self.old_owner._runtime_cleanup_unknown
            and self.saved_settings._closed and not self.saved_settings._credentials,
            "managed_real_owner_close_or_credential_clear_missing")

        # Original disconnect closes FormalHost; only this pre-Run management
        # reconnect may replace its object, never its authenticated scope pin.
        previous_host = self.host
        self.host = host
        try:
            owner, _host, _sandbox, _guard = self._entry()
            settings = owner.sequence_managed_settings
            self.check(owner is not self.old_owner and settings is not self.saved_settings
                and settings.host is host and settings.scope == host.scope and not settings._closed
                and not settings._credentials and owner.channel_projection is not self.old_owner.channel_projection,
                "managed_credential_must_not_survive_reconnect")
            policy = owner.app.capability_executor._policy
            for policy_type, provider in (
                    (MobileBeichenToolAuthoringAuthorizationPolicy, owner.app.mobile_beichen_tool_authoring),
                    (MobileSequenceAuthoringAuthorizationPolicy, owner.app.mobile_sequence_authoring),
                    (MobileDeviceReadAuthorizationPolicy, owner._device_provider)):
                self.check(type(policy) is policy_type and policy.provider is provider
                    and provider.host is host and provider.scope == host.scope, "managed_reconnect_policy_changed")
                policy = policy.delegate
            self.check(type(policy) is BeichenAuthorizationCapabilityPolicy and policy._delegate is None
                and policy._effect_authorizer == host.effect_authorizer.authorize_tool
                and policy._beichen_effect_authorizer == host.effect_authorizer.authorize_beichen_tool,
                "managed_reconnect_policy_changed")
            current = self._native("snapshot", {})
            entries = [item for item in current["entries"] if item["entry_ref"] == self.entry_mcp]
            self.check(current["restart_required"] is False and len(entries) == 1
                and entries[0]["desired_enabled"] is True and entries[0]["configuration_approved"] is True
                and entries[0]["credential_available"] is False, "managed_credential_must_not_survive_reconnect")
            physical = [item for item in owner.sequence_managed_nodes.mcp_hosts
                if item.connection.entry.entry_ref == self.entry_mcp]
            self.check(len(physical) == 1 and type(physical[0]) is MobileManagedMcpHost
                and physical[0].owner is owner.sequence_managed_nodes
                and physical[0].connection.endpoint == self.fixture["endpoint"]
                and tuple(name for _ref, name in physical[0].connection.tool_names) == ("public_sum",),
                "managed_reconnected_mcp_owner_changed")
            physical = physical[0]
            bindings = [item for item in owner.sequence_managed_nodes.owner_bindings.mcps
                if item.server_id == physical.connection.server_id and item.tool_name == "public_sum"]
            self.check(len(bindings) == 1 and bindings[0].service is physical, "managed_reconnected_mcp_owner_changed")
            binding, interface_ref = bindings[0], bindings[0].spec.card().ref_id
            self._native("credential.set", {"server_id": self.server_id, "bearer": self.fixture["bearer"]})
        except BaseException:
            self.host = previous_host
            raise
        self.mcp_binding = binding
        self.phase = "interfaces_ready"
        return {"entry_ref": self.entry_mcp, "interface_ref": interface_ref,
            "credential_storage": "runtime_memory_only", "restart_required": False, "skill_model_authored_later": True}

    def begin(self):
        self.check(self.phase == "interfaces_ready", "managed_begin_order_invalid")
        self.phase = "running"
        prompt = ("Read the real Sequence standard authoring guide, including its installed MCP/SKILL owner contracts. "
            "Only the dedicated approved synthetic public_sum MCP interface " + self.mcp_binding.spec.card().ref_id
            + " is in scope. Design your own fixed Skill named " + self.skill_id + " through sequence_authoring_put_skill, "
            "enabled=true, using no tool descriptors or new credentials. Its business task is to copy the actual prior MCP "
            "structured integer sum into public JSON {sum: that integer}; it must work for other supplied integer sums too. "
            "Write the Skill instructions, schemas and bindings yourself from the actual guide, then reread the returned installed "
            "interface before using it. Design a small reusable ability " + self.definition.protocol_id + " version 1.0.0 with "
            "one MCP node followed by your newly authored SKILL and OUTPUT. Write your own frozen graph-contract unittest, "
            "save, validate, native isolated test, publish and invoke through canonical beichen_protocol_registry_invoke with "
            "input {\"left\":2,\"right\":3}. Native unittest tests the frozen local contract, not a pretend RPC. Actual MCP "
            "execution must return 5; Skill must consume that actual structured result and return {\"sum\":5}. "
            "Core is off; this genuine Run can construct but grants no MCP/network/device permission. Use only the already approved "
            "route, no Workbench, raw network, external files, credentials, direct SQL, aliases or fake receipts. "
            "Original ledger bookkeeping is allowed. Stop on failure or unknown effect without replay. Keep the capability "
            "active for a later independent task and report its exact ID.")
        self.check(self.fixture["bearer"] not in prompt and self.state["guard"].key not in prompt, "managed_secret_in_model_prompt")
        self.fixture["bearer"] = ""
        return {"prompt": prompt, "protocol_id": self.definition.protocol_id, "expected_tool_rpc_count": 1,
            "core_enabled": False, "max_requests": None, "native_unittest_scope": "frozen_graph_contract_not_network"}

    def _tools(self, run_id):
        return original_tools(self, run_id, allowed=_READ_TOOLS | frozenset(_STAGES) | _LIFECYCLE | {"sequence_authoring_put_skill"},
            protocol_ids={self.definition.protocol_id})

    def _accept_definition(self, graph):
        self.check(graph.protocol_id == self.definition.protocol_id and graph.version == "1.0.0", "managed_model_graph_identity_invalid")
        kinds = [node.node_type for node in graph.nodes]
        self.check(len(kinds) == 3 and set(kinds) == {ProtocolNodeType.MCP, ProtocolNodeType.SKILL, ProtocolNodeType.OUTPUT},
            "managed_model_node_combination_missing")
        mcp, skill, out = [next(node for node in graph.nodes if node.node_type == kind)
            for kind in (ProtocolNodeType.MCP, ProtocolNodeType.SKILL, ProtocolNodeType.OUTPUT)]
        self.check(mcp.interface_ref.ref_id == self.mcp_binding.spec.card().ref_id
            and skill.interface_ref.ref_id == self.skill_interface and graph.entry_node == mcp.node_id
            and len(graph.bindings) == 2 and {(edge.from_node, edge.to_node) for edge in graph.bindings}
            == {(mcp.node_id, skill.node_id), (skill.node_id, out.node_id)}, "managed_model_business_order_or_owner_changed")

    def _layer(self, name, action):
        try:
            self.layers[name] = {"verified": True, **action()}
        except Exception as error:
            code = str(error)
            self.layers[name] = {"verified": False, "error_code": code if re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", code)
                else "managed_layer_incomplete", "error_type": type(error).__name__, "automatic_retry": False}

    def _authoring_layer(self, tools, run_id):
        skills = [item for item in top_tools(self, tools) if item[1].llm_name == "sequence_authoring_put_skill"]
        self.check(len(skills) == 1, "managed_model_skill_write_missing_or_repeated")
        request, result, _row = skills[0]
        self.check(request.arguments.get("skill_id") == self.skill_id and request.arguments.get("enabled") is True
            and request.arguments.get("descriptor_refs", []) == [] and result.output.get("entry_ref") == self.entry_skill
            and result.output.get("enabled") is True and result.output.get("restart_required") is False,
            "managed_model_skill_scope_or_activation_invalid")
        self.skill_interface = result.output["interface_ref"]
        self.definition, stages, proof = self._publication(tools, self.definition.protocol_id, run_id)
        self.graph = self.definition
        skill_node = next(node for node in self.definition.nodes if node.node_type == ProtocolNodeType.SKILL)
        self.skill_binding = next(item for item in self.owner.app.sequence_activation_owner.store.bindings.skills
            if item.spec.pin == TrustedNodePin.from_protocol(self.definition, skill_node.node_id))
        self.check(self.skill_binding.service.asset.entry_ref == self.entry_skill
            and self.skill_binding.definition.instructions == request.arguments["content"]
            and self.skill_binding.definition.source_sha256 == result.output["content_sha256"]
            and self.skill_binding.service.route["descriptor_refs"] == [], "managed_model_skill_material_not_frozen")
        self.owned_entries.append(self.entry_skill)
        with self.readonly(self.root / "runtime_state/beichen_hub/sequence_authoring.sqlite3") as db:
            audit = db.execute("SELECT * FROM sequence_authoring_operations WHERE execution_id=?", (str(request.execution_id),)).fetchone()
        authority = json.loads(audit["approval_json"]) if audit else {}
        self.check(audit is not None and audit["status"] == "completed" and audit["operation"] == "put_skill"
            and authority.get("authority") == "authenticated_beichen_run" and authority.get("run_id") == run_id
            and authority.get("execution_id") == str(request.execution_id) and authority.get("arguments_hash") == request.arguments_hash,
            "managed_model_skill_original_authority_missing")
        self.check(any(request.llm_name == _STAGES[0] and any(card.get("ref_id") == self.skill_interface
            for card in (result.output.get("local_skill_authoring") or {}).get("installed_interfaces", []))
            for request, result, _row in top_tools(self, tools)), "managed_model_installed_skill_interface_not_read")
        return {**proof, "guide_read": True, "skill_model_authored": True, "skill_content_sha256": self.skill_binding.definition.source_sha256,
            "native_unittest_scope": "frozen_graph_contract_not_network"}

    def _rpc_layer(self, run_id, inputs=None):
        inputs = {"left": 2, "right": 3} if inputs is None else inputs
        with self.readonly(self.owner.sequence_managed_nodes.receipt_path) as db:
            facts = [(json.loads(row[0]), json.loads(row[1])) for row in db.execute("SELECT identity_json,result_json FROM managed_operations")]
        selected = [(identity, receipt) for identity, receipt in facts if identity.get("tool") == "android:mcp-tool:" + self.server_id + ":public_sum"
            and identity.get("run_id") == run_id]
        self.check(len(selected) == 1, "managed_single_rpc_receipt_required")
        identity, receipt = selected[0]
        expected = {"sum": inputs["left"] + inputs["right"]}
        self.check(identity.get("source") == "sequence" and identity.get("arguments") == inputs
            and receipt.get("identity") == identity and receipt.get("settled") is True and receipt.get("dispatched") is True
            and receipt.get("error_code") is None and isinstance(receipt.get("result"), dict)
            and receipt["result"].get("structuredContent") == expected, "managed_rpc_result_or_identity_invalid")
        return {"actual_sdk_receipt_count": 1, "sequence_rpc_count": 1, "arguments": inputs, "output": expected,
            "operation_ids": [identity["operation_id"]], "parent_operation_id": identity["parent_operation_id"],
            "host_physical_count_still_required": True}

    def _execution_layers(self, tools, run_id, inputs):
        invokes = [item for item in top_tools(self, tools) if item[1].llm_name == _STAGES[-1]]
        self.check(len(invokes) == 1, "managed_single_canonical_invocation_missing")
        invocation = self._invocation(invokes[0], inputs)
        parent_id = str(invokes[0][0].execution_id)
        expected = {"sum": inputs["left"] + inputs["right"]}
        receipts = [item["receipt"] for item in json.loads(invocation["node_receipts_json"]) if isinstance(item.get("receipt"), dict)]
        operation_ids = {}
        for kind in ("mcp", "skill"):
            node = next(node for node in self.definition.nodes if node.node_type.value == kind)
            children = [item for item in receipts if item.get("receipt_type") == "sequence_" + kind + "_operation"]
            bindings = getattr(self.owner.app.sequence_activation_owner.store.bindings, "mcps" if kind == "mcp" else "skills")
            actual = [item for item in bindings if item.spec.pin == TrustedNodePin.from_protocol(self.definition, node.node_id)]
            self.check(bool(children) and len({item.get("operation_id") for item in children}) == 1
                and len(actual) == 1 and any(item.get("status") == "succeeded" for item in children)
                and all(item.get("node_attempt") == 1 and item.get("protocol_node_id") == node.node_id
                    and item.get("parent_operation_id") == parent_id and item.get("protocol_invocation_id") == invocation["invocation_id"]
                    and item.get("protocol_id") == self.definition.protocol_id and item.get("protocol_version") == self.definition.version
                    and item.get("binding_hash") == actual[0].spec.binding_hash and item.get("owner_id") == actual[0].spec.owner_id
                    for item in children), "managed_typed_child_owner_receipt_missing")
            operation_ids[kind] = children[0]["operation_id"]
        rpc = self._rpc_layer(run_id, inputs)
        self.check(rpc["operation_ids"] == [operation_ids["mcp"]] and rpc["parent_operation_id"] == parent_id,
            "managed_journal_rpc_operation_unbound")
        llm_owner = self.owner.sequence_managed_nodes.llm_owner
        self.check(type(llm_owner) is MobileBeichenSequenceLlmOwner and llm_owner.host is self.host,
            "managed_independent_beichen_model_owner_missing")
        with self.readonly(llm_owner.path) as db:
            facts = [(json.loads(row[0]), json.loads(row[1])) for row in db.execute("SELECT identity_json,result_json FROM model_operations")]
        selected = [(identity, result) for identity, result in facts if identity.get("run_id") == run_id
            and identity.get("parent_operation_id") == parent_id and identity.get("operation_id") == operation_ids["skill"]]
        self.check(len(selected) == 1, "managed_original_skill_model_operation_missing_or_repeated")
        identity, result = selected[0]
        self.check(identity.get("instruction") == self.skill_binding.definition.instructions
            and identity.get("capability_ids") == [] and identity.get("result_format") == "json"
            and identity.get("arguments") == {"mcp_structured": expected}
            and identity.get("output_schema") == self.skill_binding.service.route["output_schema"]
            and result.get("status") == "completed" and result.get("output") == expected
            and result.get("committed_at") and any(step.get("output") == expected for step in invokes[0][1].output.get("steps", [])),
            "managed_skill_original_model_result_or_lineage_invalid")
        self.business_verified_run_ids.add(run_id)
        return {"invocation_id": invocation["invocation_id"], "parent_operation_id": parent_id,
            "typed_child_owner_receipts": ["sequence_mcp_operation", "sequence_skill_operation"],
            "mcp_rpc": rpc, "skill_model": {"verified": True, "operation_id": operation_ids["skill"],
                "parent_operation_id": parent_id, "same_original_run": True, "source": "independent_beichen_llm_gateway",
                "skill_content_sha256": self.skill_binding.definition.source_sha256, "workbench_required": False,
                "tool_descriptors": [], "output": expected}, "output": expected,
            "parent_receipt_contract": "canonical_read_no_top_level_effect", "top_level_effect_receipt_present": False}

    def observe(self, session_id, run_id):
        self.check(self.phase == "running" and self.bound_run == (session_id, run_id), "managed_observe_order_invalid")
        run = self.run_check(self.bridge, session_id, run_id)
        if run["run_status"] not in {"completed", "failed", "cancelled", "timed_out"}:
            return {"verified": False, "completed": False, "run_status": run["run_status"]}
        self._layer("original_run_delivery", lambda: self._run_layer(run))
        self._layer("mcp_rpc", lambda: self._rpc_layer(run_id))
        tools = None
        def read_tools():
            nonlocal tools
            tools = self._tools(run_id)
            return {"original_tool_count": len(tools)}
        self._layer("original_tools", read_tools)
        if tools is not None:
            self._layer("model_authoring_graph", lambda: self._authoring_layer(tools, run_id))
            self._layer("canonical_journal", lambda: self._execution_layers(tools, run_id, {"left": 2, "right": 3}))
        else:
            self.layers["model_authoring_graph"] = self.layers["canonical_journal"] = {"verified": False, "error_code": "managed_original_tools_incomplete"}
        publication = self.publications.get(self.definition.protocol_id, {}).get("proof", {})
        self.proof = {**publication, "verified": all(item["verified"] for item in self.layers.values()), "completed": True,
            "session_id": session_id, "run_id": run_id, "protocol_id": self.definition.protocol_id,
            "layers": dict(self.layers), "diagnostics": list(self.diagnostics), "request_count": self.guard.count,
            "max_requests": None, "automatic_retry": False, "host_physical_count_still_required": True}
        self.phase = "observed"
        return dict(self.proof)

    def _run_layer(self, run):
        self.check(run["run_status"] == "completed" and run["final_count"] == 1 and run["final_acked"]
            and run["ui_receipt_count"] == 1 and run["final_preview_matches"], "managed_original_run_or_ui_delivery_incomplete")
        return {"run_status": "completed", "final_ui_ack_count": 1}

    def reuse_begin(self):
        self._start_reuse()
        return {"prompt": "In this new task, discover and invoke existing capability " + self.definition.protocol_id
            + " through its original canonical tool with {\"left\":2,\"right\":7}. "
            "Use the same approved MCP and frozen Skill; require real MCP and Skill output {\"sum\":9}. "
            "Do not create or replace any Skill/candidate/publication, use Workbench, raw network, credentials or external files. "
            "After actual completion, read the lifecycle revision and set_enabled(enabled=false, expected_revision) only for this "
            "exact test ability. Preserve all versions/files/receipts and both built-in guides. Stop on failure/unknown effect; no replay.",
            "protocol_id": self.definition.protocol_id, "reuse_only": True}

    def reuse_observe(self, session_id, run_id):
        self.check(self.reuse_pending and self.reuse_proof is None and session_id != self.first_run[0] and run_id != self.first_run[1],
            "managed_reuse_not_new_task")
        tools, _run = self._completed_run(session_id, run_id)
        self.check(tools is not None and not any(item[1].llm_name in _STAGES[1:5] or item[1].llm_name == "sequence_authoring_put_skill"
            for item in tools), "managed_reuse_recreated_material")
        execution = self._execution_layers(tools, run_id, {"left": 2, "right": 7})
        top = top_tools(self, tools)
        self.check(next(index for index, item in enumerate(top) if item[1].llm_name == _STAGES[-1])
            < next(index for index, item in enumerate(top) if item[1].llm_name == "sequence_authoring_set_enabled"),
            "managed_cleanup_before_reuse_completion")
        self.reuse_proof = {"verified": True, "completed": True, "session_id": session_id, "run_id": run_id,
            "different_task": True, "candidate_recreated": False, **execution, "cleanup": self._verify_lifecycle(tools),
            "request_count": self.guard.count, "original_final_ui_ack": True}
        self.phase = "reused"
        return dict(self.reuse_proof)

    def cleanup(self):
        self.check(self.phase in {"observed", "reused"} and self.owner is self.bridge._require_owner(), "managed_cleanup_order_or_owner_invalid")
        self._native("credential.clear", {"server_id": self.server_id})
        if (self.bound_run is None or self.bound_run[1] not in self.business_verified_run_ids
                or self.owner.sequence_managed_nodes.health()["active_owner_leases"] != 0):
            return {"managed_entries_removed": False, "dedicated_credential_cleared": True,
                "full_cleanup_confirmed": False, "pending_cleanup": True, "retained_protocol_id": self.definition.protocol_id,
                "cleanup_reason": "original_business_or_physical_quiescence_unverified", "automatic_retry": False}
        snapshot = self._native("snapshot", {})
        present = {item["entry_ref"] for item in snapshot["entries"]}
        for ref in (self.entry_skill, self.entry_mcp):
            if ref in present and ref not in self.before_entries:
                self._save("remove", entry_ref=ref)
        snapshot = self._native("snapshot", {})
        self.check({item["entry_ref"]: item for item in snapshot["entries"]} == self.before_entries
            and "credential:android:mcp:" + self.server_id not in self.owner.sequence_managed_settings._credentials,
            "managed_only_new_entries_cleanup_unconfirmed")
        self.cleaned, self.phase = True, "cleaned"
        return {"managed_entries_removed": True, "dedicated_credential_cleared": True, "existing_managed_entries_unchanged": True,
            "full_cleanup_confirmed": False, "retained_protocol_id": self.definition.protocol_id,
            "published_graph_new_calls_stopped": self.reuse_proof is not None, "history_preserved": True,
            "published_graph_removal_available": True, "restart_required": snapshot["restart_required"]}

    def snapshot(self):
        guard = self.state.get("guard")
        return {"phase": self.phase, "layers": dict(self.layers), "diagnostics": list(self.diagnostics),
            "local_rpc_transport": guard.rpc_snapshot() if callable(getattr(guard, "rpc_snapshot", None)) else None,
            "execution_proof": self.proof, "managed_entries_removed": self.cleaned, "full_cleanup_confirmed": False,
            "retained_protocol_id": None if self.definition is None else self.definition.protocol_id,
            "pending_cleanup": self.reuse_proof is None or not self.cleaned, "automatic_retry": False}

    def finish(self):
        result = super().finish()
        self.check(self.cleaned and self.owner.sequence_managed_nodes.health()["active_owner_leases"] == 0,
            "managed_business_cleanup_incomplete")
        rpc = self.guard.rpc_snapshot()
        self.check(rpc["tool_rpc_attempts"] == 2 and rpc["blocked_attempts"] == 0, "managed_transport_rpc_count_or_rejection_invalid")
        return {**result, **self.snapshot(), "business_quiescent": True, "published_graph_removal_available": True,
            "published_graph_new_calls_stopped": True, "cleanup_scope": "new_managed_entries_only_published_graph_retained"}


def create_registered_managed_sequence_probe(bridge, namespace):
    return RegisteredManagedSequenceProbe(bridge, namespace)
