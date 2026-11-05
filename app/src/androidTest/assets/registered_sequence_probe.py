"""Passive evidence for model-authored Sequences, not a candidate supplier.

Only the ordinary model tools create, test, publish, invoke and stop new calls.
The observer reads original journals and never registers a provider or executes.
"""
import json
import os
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities.builtins import _protocol_model_dump
from core.beichen_hub.capabilities.builtins import _ListAbilityProtocolsHandler
from core.beichen_hub.errors import HUB_CAPABILITY_UNKNOWN, HubRuntimeError
from core.beichen_hub.contracts import (
    AbilityProtocol, ProtocolBinding, ProtocolInterfaceKind, ProtocolInterfaceRef,
    ProtocolNode, ProtocolNodeType, canonical_json_hash, sequence_canonical_hash,
)
from core.beichen_hub.xingshi_graph.notebook_v3 import LEDGER_COMPLETION_SUMMARY_HINT, NOTEBOOK_V3_MAX_ACTIVE_TASKS
from mobile_sequence_guidance import SEQUENCE_GUIDE_ID, XINGSHI_GUIDE_ID, standard_guidance_protocols
from mobile_sequence_authoring import _Guard, _Handler
from mobile_sequence_nodes import TrustedNodePin
from mobile_sequence_sandbox import (
    BINDING_KEY, RUNNER_PROFILE, SCRIPT_REF, MobileSequenceSandboxOwner,
    PublishedIsolatedScriptBinding, isolated_python_interface_card,
)


# HOST_ONLY schema fixtures, never included in a device/model prompt.
_FILES = ({"path": "implementation.py", "content": "def run(value):\n    return {'value': value * 2}\n"},
    {"path": "tests/test_implementation.py", "content":
        "import unittest\nfrom ..implementation import run\nclass Calculation(unittest.TestCase):\n"
        "    def test_result(self):\n        self.assertEqual(run(4), {'value': 8})\n"})
_READ_TOOLS = frozenset({"beichen_explore_package", "beichen_list_capabilities",
    "beichen_describe_capability", "beichen_protocol_registry_list", "beichen_protocol_registry_describe",
    "sequence_authoring_inspect_candidate"})
_STAGES = ("sequence_authoring_guide", "sequence_authoring_save_candidate",
    "sequence_authoring_validate_candidate", "sequence_authoring_test_candidate",
    "sequence_authoring_publish_candidate", "beichen_protocol_registry_invoke")
_CANDIDATE_WRITES = frozenset({"save_candidate", "test_candidate", "publish_candidate"})
_LIFECYCLE = frozenset({"sequence_authoring_lifecycle", "sequence_authoring_set_enabled"})
_LEDGER_TOOLS = {"xsy_ledger_write": "xsy.notebook.ledger_write",
    "xsy_ledger_query": "xsy.notebook.ledger_query", "xsy_ledger_clear": "xsy.notebook.ledger_clear"}
_TERMINAL = frozenset({"completed", "failed", "cancelled", "timed_out"})


def guide_read_kind(request, result):
    if result.status.value != "succeeded" or not isinstance(result.output, dict):
        return None
    output = result.output
    if (result.llm_name == _STAGES[0] and request.capability_id == "beichen.sequence.authoring.guide"
            and request.side_effect is not None and request.side_effect.value == "read"
            and output.get("section") == request.arguments.get("section", "workflow")
            and output.get("manual") == "00_project_guidance/modules/sequence_protocol.md"
            and isinstance(output.get("instructions"), list) and output["instructions"]):
        return "sequence_authoring_guide"
    if (result.llm_name == "beichen_describe_capability"
            and request.capability_id == "beichen.describe_capability"
            and request.arguments.get("name") == SEQUENCE_GUIDE_ID
            and request.arguments.get("target_kind") == "ability_protocol"):
        expected = next(item for item in standard_guidance_protocols() if item.protocol_id == SEQUENCE_GUIDE_ID)
        if (output.get("target_kind") == "ability_protocol" and output.get("target_id") == SEQUENCE_GUIDE_ID
                and output.get("definition") == _protocol_model_dump(expected)):
            return "beichen_describe_capability_standard_guide"
    return None


def discovery_no_effect(request, result, row, effect):
    return (request.llm_name == "beichen_describe_capability"
        and request.capability_id == "beichen.describe_capability" and result.status.value == "failed"
        and result.error_code == "HUB-CAPABILITY-UNKNOWN" and request.side_effect is not None
        and request.side_effect.value == "none" and row["status"] == "completed"
        and row["effect_stage"] == "result_recorded" and effect is None)


def ledger_result_valid(request, result):
    output = result.output
    if not isinstance(output, dict):
        return False
    if request.llm_name == "xsy_ledger_write":
        task = output.get("task")
        return (set(output) == {"task"} and isinstance(task, dict)
            and set(task) == {"ledger_task_id", "updated_at"}
            and isinstance(task["ledger_task_id"], str) and 0 < len(task["ledger_task_id"]) <= 160
            and isinstance(task["updated_at"], str) and bool(task["updated_at"])
            and (request.arguments.get("ledger_task_id") is None
                or request.arguments["ledger_task_id"] == task["ledger_task_id"]))
    if request.llm_name == "xsy_ledger_query":
        tasks = output.get("tasks")
        return (set(output) == {"tasks"} and isinstance(tasks, list)
            and len(tasks) <= NOTEBOOK_V3_MAX_ACTIVE_TASKS and all(isinstance(task, dict)
                and isinstance(task.get("ledger_task_id"), str) and bool(task["ledger_task_id"])
                and type(task.get("ordinal")) is int and isinstance(task.get("updated_at"), str)
                for task in tasks) and (request.arguments.get("ledger_task_id") is None
                    or len(tasks) == 1 and tasks[0]["ledger_task_id"] == request.arguments["ledger_task_id"]))
    count = output.get("cleared_count")
    return (request.llm_name == "xsy_ledger_clear" and not request.arguments
        and type(count) is int and 0 <= count <= NOTEBOOK_V3_MAX_ACTIVE_TASKS
        and type(output.get("cleared")) is bool and output["cleared"] == (count > 0)
        and set(output) == ({"cleared", "cleared_count", "completion_summary_hint"} if count
            else {"cleared", "cleared_count"})
        and (not count or output["completion_summary_hint"] == LEDGER_COMPLETION_SUMMARY_HINT))


def _protocol_id(token):
    return "android.acceptance.sequence.r" + token.replace("-", "")


def _definition(protocol_id):
    """HOST_ONLY schema fixture and pre-Send identity, not model material."""
    schema = {"type": "object", "properties": {"value": {"type": "integer"}},
        "required": ["value"], "additionalProperties": False}
    return AbilityProtocol(protocol_id=protocol_id, protocol_name="Registered isolated doubling", version="1.0.0",
        description="HOST_ONLY schema fixture and passive identity, not model-supplied publication material.",
        entry_node="calculate", nodes=[ProtocolNode(node_id="calculate", node_type=ProtocolNodeType.SCRIPT,
            title="Isolated doubling", interface_ref=ProtocolInterfaceRef(kind=ProtocolInterfaceKind.SCRIPT, ref_id=SCRIPT_REF),
            metadata={BINDING_KEY: {"source_path": "implementation.py", "entrypoint": "run",
                "input_schema": schema, "output_schema": schema}, "tool_argument_bindings": {"value": {"context_key": "value"}}}),
            ProtocolNode(node_id="out", node_type=ProtocolNodeType.OUTPUT, title="Result")],
        bindings=[ProtocolBinding(from_node="calculate", to_node="out")])


def original_model_call_evidence(probe, request, result, row, repository):
    """Classify an authorized original READ or a frozen catalog rejection only."""
    app = probe.owner.app
    snapshots = getattr(getattr(app, "xingshi_graph", None), "prompt_snapshots", None)
    host = getattr(probe, "host", None)
    if (snapshots is None or host is None or row["status"] != "completed"
            or row["effect_stage"] != "result_recorded"
            or ("late_result_payload" in row.keys() and row["late_result_payload"] is not None)
            or repository._decode_effect_receipt(row) is not None
            or request.arguments_hash != canonical_json_hash(request.arguments)
            or any(getattr(request, name, None) != getattr(result, name, None) for name in (
                "run_id", "invocation_id", "execution_id", "tool_call_id", "capability_id", "llm_name",
                "catalog_generation", "catalog_hash"))):
        return False
    record = app.runtime_state.run_repository.get(request.run_id)
    caller = repository._decode_binding(row)
    snapshot = snapshots.get_for_invocation(request.invocation_id)
    if record is None or caller is None or snapshot is None:
        return False
    event, catalog = record.root_event, snapshot.capability_catalog
    expected_scope = host.governance.trusted_host_scope(event.session.session_id)
    thread = snapshot.logical_work_thread
    if (record.state.run_id != request.run_id or caller.run_id != request.run_id
            or caller.invocation_id != request.invocation_id or caller.origin_kind.value != "model"
            or caller.parent_operation_id is not None or caller.source_adapter != event.source.adapter
            or caller.source_instance_id != event.source.instance_id
            or event.source.metadata.get("beichen_trusted_host_scope") != expected_scope
            or getattr(probe, "bound_run", None) != (event.session.session_id, request.run_id)
            or snapshot.run_id != request.run_id or snapshot.invocation_id != request.invocation_id
            or snapshot.root_event_id != event.event_id or snapshot.work_mode_id != catalog.work_mode_id
            or snapshot.control_mode != catalog.control_mode or catalog.generation != request.catalog_generation
            or catalog.catalog_hash != request.catalog_hash
            or (caller.logical_thread_id, caller.logical_thread_generation) != (
                thread.thread_id if thread is not None else None, thread.generation if thread is not None else None)):
        return False
    definitions = [item for item in catalog.capabilities if item.capability_id == request.capability_id
        and item.llm_name == request.llm_name and item.side_effect == request.side_effect]
    if len(definitions) != 1:
        return False
    definition = definitions[0]
    registry = app.capability_registry
    with registry._lock:
        generation = registry._history.get(catalog.generation)
        registration = generation.registrations.get(definition.capability_id) if generation is not None else None
    if registration is None or registration.definition != definition:
        return False
    grant = repository._decode_invocation_grant(row)
    try:
        resolved = registry.resolve(catalog, request.llm_name)
    except HubRuntimeError as error:
        # The original resolver rejects missing D2/D3 projection before any handler.
        return (result.status.value == "failed" and error.code == result.error_code == HUB_CAPABILITY_UNKNOWN
            and error.message == result.error_message and not definition.foundational
            and definition.capability_id not in catalog.provider_capability_ids
            and grant is None and result.output is None and not result.response_attachments
            and getattr(app.agent_runner, "_allow_legacy_model_without_invocation_grant", True) is False)
    handler_type = type(registration.handler)
    handler_module = sys.modules.get(handler_type.__module__)
    if (resolved is not registration or result.status.value != "succeeded" or definition.side_effect.value != "read"
            or not handler_type.__module__.startswith("core.beichen_hub.")
            or getattr(handler_module, handler_type.__name__, None) is not handler_type
            or not Draft202012Validator(definition.input_schema).is_valid(request.arguments)):
        return False
    if definition.foundational:
        return grant is None
    model = snapshot.model_binding
    return (grant is not None and model is not None and grant.used_count > 0
        and grant.definition_hash == definition.definition_hash
        and all(getattr(grant, name) == getattr(request, name) for name in (
            "capability_id", "llm_name", "run_id", "invocation_id", "catalog_generation", "catalog_hash"))
        and grant.work_mode_id == catalog.work_mode_id and grant.control_mode == catalog.control_mode
        and grant.logical_work_thread_id == caller.logical_thread_id
        and grant.logical_work_thread_generation == caller.logical_thread_generation
        and grant.provider_id == model.channel_id and grant.model_id == model.model_id
        and grant.configuration_revision == model.configuration_revision
        and grant.model_generation == request.runtime_generation)


def original_tools(probe, run_id, *, allowed, protocol_ids=(), child_capability_ids=(), undispatched_no_effect=None):
    repository = probe.owner.app.runtime_state.tool_executions
    with probe.readonly(probe.state["runtime_db"]) as db:
        rows = db.execute("SELECT * FROM tool_executions WHERE run_id=? ORDER BY rowid", (run_id,)).fetchall()
        threads = db.execute("SELECT thread_id,thread_generation FROM logical_work_thread_runs WHERE run_id=?", (run_id,)).fetchall()
    record = probe.owner.app.runtime_state.run_repository.get(run_id)
    probe.check(bool(rows) and record is not None and str(record.state.run_id) == run_id, "sequence_original_tools_missing")
    tools = []
    for row in rows:
        probe.check(row["result_payload"] is not None and row["status"] == "completed"
            and row["effect_stage"] == "result_recorded", "sequence_tool_effect_unsettled")
        request, result, caller = repository._decode_request(row), repository._decode_result(row), repository._decode_binding(row)
        probe.check(request.run_id == result.run_id == run_id
            and request.execution_id == result.execution_id == row["execution_id"]
            and request.invocation_id == result.invocation_id and request.tool_call_id == result.tool_call_id
            and request.capability_id == result.capability_id and request.llm_name == result.llm_name
            and request.arguments_hash == canonical_json_hash(request.arguments)
            and caller is not None and caller.run_id == run_id and caller.invocation_id == request.invocation_id
            and caller.source_adapter == record.root_event.source.adapter
            and caller.source_instance_id == record.root_event.source.instance_id, "sequence_original_tool_identity_changed")
        if result.status.value != "succeeded":
            probe.check(caller.origin_kind.value == "model" and caller.parent_operation_id is None
                and (discovery_no_effect(request, result, row, repository._decode_effect_receipt(row))
                    or original_model_call_evidence(probe, request, result, row, repository)
                    or undispatched_no_effect is not None and undispatched_no_effect(request, result, row, repository)),
                "sequence_failed_or_unknown_business_effect")
        elif caller.origin_kind.value == "ability_protocol":
            probe.check(request.capability_id in child_capability_ids and caller.parent_operation_id
                and caller.protocol_invocation_id and caller.protocol_node_id, "sequence_unrequested_child_tool")
        else:
            probe.check(caller.origin_kind.value == "model" and caller.parent_operation_id is None
                and (result.llm_name in allowed or _LEDGER_TOOLS.get(result.llm_name) == request.capability_id
                    or original_model_call_evidence(probe, request, result, row, repository)),
                "sequence_unrequested_tool_executed")
            if result.llm_name in _LEDGER_TOOLS:
                probe.check(len(threads) == 1 and caller.thread_bound
                    and caller.logical_thread_id == threads[0]["thread_id"]
                    and caller.logical_thread_generation == threads[0]["thread_generation"]
                    and repository._decode_effect_receipt(row) is None and ledger_result_valid(request, result),
                    "sequence_harness_ledger_unbound_or_unsettled")
        if result.llm_name == "beichen_protocol_registry_invoke":
            probe.check(request.arguments.get("protocol_id") in protocol_ids, "sequence_unrequested_protocol_executed")
        tools.append((request, result, row))
    return tools


def top_tools(probe, tools):
    repository = probe.owner.app.runtime_state.tool_executions
    return [item for item in tools if (caller := repository._decode_binding(item[2])).origin_kind.value == "model"
        and caller.parent_operation_id is None]


def authoring_stages(tools, protocol_id, check, *, require_invoke=True):
    guides = [item for item in tools if guide_read_kind(item[0], item[1]) is not None]
    check(bool(guides), "sequence_model_did_not_read_real_authoring_guide")
    publications = [item for item in tools if item[1].llm_name == _STAGES[4]
        and item[1].status.value == "succeeded" and isinstance(item[1].output, dict)
        and item[1].output.get("protocol_id") == protocol_id]
    check(len(publications) == 1, "sequence_required_publication_missing_or_repeated")
    candidate_id = publications[0][1].output.get("candidate_id")
    check(isinstance(candidate_id, str) and bool(candidate_id), "sequence_published_candidate_missing")
    saved = [item for item in tools if item[1].llm_name == _STAGES[1] and item[1].status.value == "succeeded"
        and item[0].arguments.get("definition", {}).get("protocol_id") == protocol_id]
    selected = [item for item in saved if item[1].output.get("candidate_id") == candidate_id]
    check(len(selected) == 1, "sequence_required_save_missing_or_repeated")
    for draft in saved:
        if draft == selected[0]:
            continue
        draft_id = draft[1].output.get("candidate_id")
        validation = [item for item in tools if item[1].llm_name == _STAGES[2]
            and item[1].status.value == "succeeded" and isinstance(item[1].output, dict)
            and item[1].output.get("candidate_id") == draft_id]
        check(isinstance(draft_id, str) and bool(validation)
            and all(item[1].output.get("valid") is False and "freeze_ref" not in item[1].output
                and item[1].output.get("isolated_test") == "not_run"
                and item[1].output.get("execution_trust") is False for item in validation)
            and not any(item[1].llm_name in _STAGES[3:5] and isinstance(item[1].output, dict)
                and item[1].output.get("candidate_id") == draft_id for item in tools),
            "sequence_unused_candidate_not_unexecuted_static_failure")
    stages = {_STAGES[0]: guides[0], _STAGES[1]: selected[0]}
    for name in _STAGES[2:5]:
        matches = [item for item in tools if item[1].llm_name == name
            and item[1].status.value == "succeeded" and isinstance(item[1].output, dict)
            and item[1].output.get("candidate_id") == candidate_id
            and (name != _STAGES[2] or item[1].output.get("valid") is True)
            and (name != _STAGES[3] or item[1].output.get("isolated_test") == "passed")]
        check(len(matches) == 1, "sequence_required_stage_missing_or_repeated")
        stages[name] = matches[0]
    if require_invoke:
        matches = [item for item in tools if item[1].llm_name == _STAGES[-1]
            and item[0].arguments.get("protocol_id") == protocol_id]
        check(len(matches) == 1, "sequence_required_invoke_missing_or_repeated")
        stages[_STAGES[-1]] = matches[0]
    positions = [tools.index(item) for item in stages.values()]
    check(positions == sorted(positions), "sequence_original_stage_order_changed")
    return stages


class RegisteredSequenceProbe:
    def __init__(self, bridge, namespace):
        self.bridge, self.state = bridge, namespace["_state"]
        self.check, self.scope = namespace["_check"], namespace["_scope"]
        self.run_check, self.readonly = namespace["_run"], namespace["_readonly"]
        self.owner = self.sandbox = self.guard = self.definition = self.proof = None
        self.host = self.scope_pin = self.root = self.token = self.bound_run = None
        self.runtime = self.runtime_generation = self.expected_guides = None
        self.before_candidates, self.calls_before = frozenset(), 0
        self.publications, self.reuse_proof, self.reuse_pending = {}, None, False

    def _catalog_entry(self):
        host, guard = self.scope(self.bridge), self.state["guard"]
        self.check(self.state["core"] is False and host.governance.status()["beichen_core_enabled"] is False,
            "sequence_core_off_required_without_toggle")
        self.check(guard is not None and guard.max_requests is None and not guard.no_live and guard.blocked == 0
            and type(guard.count) is int and guard.count >= 0, "sequence_registered_unlimited_guard_required")
        root = host.database.path.parent.resolve()
        pin = tuple(getattr(host.scope, key) for key in ("workspace_id", "person_id", "auth_session_id", "auth_generation"))
        self.check(root == Path(self.state["root"]).resolve(), "sequence_registered_root_changed")
        if self.host is not None:
            self.check(host is self.host and pin == self.scope_pin and root == self.root
                and self.state["token"] == self.token and guard is self.guard, "sequence_catalog_binding_changed")
        return host, guard, root, pin

    def _prepare_catalog(self, definition):
        host, guard, root, pin = self._catalog_entry()
        token = self.state["token"]
        self.check(isinstance(token, str) and re.fullmatch(r"[a-f0-9-]{36}", token), "sequence_probe_token_invalid")
        packages = root / "runtime_state/beichen_hub/sequence_protocol_packages"
        database = packages.parent / "sequence_authoring.sqlite3"
        self.check(not packages.is_symlink() and packages.resolve().is_relative_to(root)
            and (not packages.exists() or packages.is_dir()), "sequence_package_baseline_unavailable")
        before = frozenset(item.name for item in packages.iterdir()) if packages.exists() else frozenset()
        self.check(not database.is_symlink() and database.resolve().is_relative_to(root)
            and (not database.exists() or database.is_file()), "sequence_publication_baseline_unavailable")
        if database.exists():
            with self.readonly(database) as db:
                table = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='sequence_authoring_publications'").fetchone()
                existing = db.execute("SELECT protocol_id FROM sequence_authoring_publications WHERE protocol_id=? LIMIT 1",
                    (definition.protocol_id,)).fetchone() if table else None
            self.check(existing is None, "sequence_probe_protocol_already_registered")
        guides = {item.protocol_id: item for item in standard_guidance_protocols()}
        self.check(set(guides) == {SEQUENCE_GUIDE_ID, XINGSHI_GUIDE_ID}, "sequence_default_abilities_changed")
        self.host, self.guard, self.root, self.scope_pin, self.token = host, guard, root, pin, token
        self.definition, self.before_candidates, self.calls_before, self.expected_guides = definition, before, guard.count, guides

    def _entry(self):
        host, guard, root, _pin = self._catalog_entry()
        owner = self.bridge._require_owner()
        self.check(owner.formal_host is host and host.app is owner.app and not hasattr(owner, "workbench")
            and owner.app.runtime.lifecycle_status.value == "running" and owner.app.project_root.resolve() == root,
            "sequence_registered_owner_changed")
        sandbox = owner.app.mobile_sequence_authoring.sandbox_owner
        self.check(type(sandbox) is MobileSequenceSandboxOwner and owner.app.mobile_sequence_sandbox is sandbox,
            "sequence_real_sandbox_owner_missing")
        port = getattr(self.bridge, "_sequence_execution_port", None)
        self.check(port is not None and port is owner.sequence_execution_port and port is sandbox.native_port,
            "sequence_native_port_not_original")
        self.check(callable(getattr(port, "getClass", None))
            and str(port.getClass().getName()) == "com.yichen.android.MobileSequenceExecutionPort", "sequence_native_java_port_required")
        self.check(owner.app.sequence_interfaces.get(isolated_python_interface_card().ref()) == isolated_python_interface_card(),
            "sequence_registered_script_interface_changed")
        self.check(owner.app.mobile_sequence_authoring._root().resolve() == root / "runtime_state/beichen_hub/sequence_protocol_packages",
            "sequence_registered_package_owner_changed")
        bundled = owner.app.sequence_activation_owner.store.bundled_protocols
        self.check({item[0] for item in bundled} == set(self.expected_guides)
            and all(owner.app.sequence_protocols.get(key) == value for key, value in self.expected_guides.items()),
            "sequence_default_abilities_changed")
        self._check_interfaces(owner.app)
        if self.owner is not None:
            self.check(owner is self.owner and sandbox is self.sandbox and guard is self.guard, "sequence_owner_replaced_during_probe")
            self.check(owner.app.runtime is self.runtime and owner.app.runtime.generation == self.runtime_generation,
                "sequence_runtime_replaced_during_probe")
        return owner, host, sandbox, guard

    def _check_interfaces(self, app):
        pass

    def bind_owner(self, session_id, run_id, *, diagnostics=None):
        diagnostics = {} if diagnostics is None else diagnostics
        diagnostics["diagnostic_stage"] = "owner_entry"
        self.check(self.definition is not None and (self.proof is None or self.reuse_pending), "sequence_owner_binding_order_invalid")
        self.check(isinstance(session_id, str) and session_id and isinstance(run_id, str) and run_id
            and (self.bound_run is None or self.bound_run == (session_id, run_id)), "sequence_owner_run_changed")
        owner, _host, sandbox, guard = self._entry()
        diagnostics["diagnostic_stage"] = "run_read"
        self.run_check(self.bridge, session_id, run_id)
        record = owner.app.runtime_state.run_repository.get(run_id)
        diagnostics["diagnostic_stage"] = "binding_pin"
        self.check(record is not None and str(record.state.run_id) == run_id
            and record.root_event.session.session_id == session_id, "sequence_original_run_binding_changed")
        self.check(type(owner.app.runtime.generation) is int and owner.app.runtime.generation > 0, "sequence_runtime_generation_invalid")
        self.owner, self.sandbox, self.guard, self.bound_run = owner, sandbox, guard, (session_id, run_id)
        self.runtime, self.runtime_generation = owner.app.runtime, owner.app.runtime.generation
        return {"bound": True, "protocol_id": self.definition.protocol_id, "session_id": session_id, "run_id": run_id}

    def begin(self):
        self.check(self.definition is None, "sequence_probe_already_begun")
        self._prepare_catalog(_definition(_protocol_id(self.state["token"])))
        prompt = ("Read the real Sequence standard authoring guide and installed SCRIPT interface with original ordinary tools. "
            "Design and write your own small reusable capability " + self.definition.protocol_id + " version 1.0.0. "
            "Business input is an integer value, result is {value: twice that integer}. Include one original TOOL node that "
            "reads beichen_tools_guide (no arguments, no effects), then one native isolated SCRIPT transformation and an OUTPUT. "
            "Choose node IDs and write UTF-8 implementation plus real unittest edge cases yourself. No supplied code or graph exists. "
            "Discover/describe tools before use. Save, validate, use the returned freeze_ref for actual native tests, publish and "
            "invoke only canonical beichen_protocol_registry_invoke with input {\"value\":4}; require actual output {\"value\":8}. "
            "The current authenticated Beichen Run may construct with core off, but construction grants no runtime permissions. "
            "Do not use Workbench, phone, external files, network, credentials, direct SQL, compatibility aliases or fabricated receipts. "
            "Original current-thread ledger bookkeeping is allowed. Stop on business failure or unknown effect without replay. "
            "Keep the publication active for a separate later task; report the exact ID and actual result.")
        return {"prompt": prompt, "protocol_id": self.definition.protocol_id, "core_enabled": False,
            "default_guide_version": self.expected_guides[SEQUENCE_GUIDE_ID].version,
            "default_guide_source": "static_expected_until_owner_bind", "max_requests": None, "cleanup_required": True}

    def _tools(self, run_id):
        return original_tools(self, run_id, allowed=_READ_TOOLS | frozenset(_STAGES) | _LIFECYCLE | {"beichen_tools_guide"},
            protocol_ids={self.definition.protocol_id}, child_capability_ids={"beichen.tools.authoring.guide"},
            undispatched_no_effect=self._check_undispatched_sequence_choice)

    def _check_undispatched_sequence_choice(self, request, result, row, repository):
        if (row["status"] != "completed" or row["effect_stage"] != "result_recorded"
                or result.status.value != "failed" or repository._decode_effect_receipt(row) is not None
                or request.arguments_hash != canonical_json_hash(request.arguments)
                or result.catalog_generation != request.catalog_generation or result.catalog_hash != request.catalog_hash):
            return False
        runner = getattr(self.owner.app, "agent_runner", None)
        if getattr(runner, "_allow_legacy_model_without_invocation_grant", True) is not False:
            return False
        registry = self.owner.app.capability_registry
        with registry._lock:
            generation = registry._history.get(request.catalog_generation)
            registration = generation.registrations.get(request.capability_id) if generation is not None else None
        if (registration is None or registration.definition.capability_id != request.capability_id
                or registration.definition.llm_name != request.llm_name
                or registration.definition.side_effect != request.side_effect or registration.definition.foundational):
            return False
        provider = self.owner.app.mobile_sequence_authoring
        operation = {"sequence_authoring_lifecycle": "lifecycle",
            "sequence_authoring_inspect_candidate": "inspect_candidate",
            "sequence_authoring_publish_candidate": "publish_candidate"}.get(request.llm_name)
        if operation is not None:
            expected = provider.definitions[operation]
            if (request.capability_id != expected.capability_id or request.side_effect != expected.side_effect
                    or registration.definition.input_schema != expected.input_schema
                    or type(registration.guard) is not _Guard or type(registration.handler) is not _Handler
                    or registration.guard.provider is not provider or registration.handler.provider is not provider
                    or registration.handler.operation != operation):
                return False
        elif (request.llm_name != "beichen_protocol_registry_list"
                or request.capability_id != "beichen.protocol_registry.list" or request.side_effect.value != "read"
                or type(registration.handler) is not _ListAbilityProtocolsHandler):
            return False
        grant = repository._decode_invocation_grant(row)
        # Original non-foundational model execution must consume D3 before a
        # handler. UNKNOWN with no grant is catalog disclosure rejection only.
        if result.error_code == "HUB-CAPABILITY-UNKNOWN":
            return request.side_effect.value == "read" and grant is None
        if (operation != "publish_candidate" or result.error_code != "HUB-CAPABILITY-ARGUMENTS-INVALID"
                or grant is None or grant.definition_hash != registration.definition.definition_hash
                or any(getattr(grant, name) != getattr(request, name) for name in (
                    "capability_id", "llm_name", "run_id", "invocation_id", "catalog_generation", "catalog_hash"))):
            return False
        return not Draft202012Validator(registration.definition.input_schema).is_valid(request.arguments)

    def _accept_definition(self, definition):
        self.check(definition.protocol_id == self.definition.protocol_id and definition.version == "1.0.0",
            "sequence_model_definition_identity_changed")
        kinds = [node.node_type for node in definition.nodes]
        self.check(len(kinds) == 3 and set(kinds) == {ProtocolNodeType.TOOL, ProtocolNodeType.SCRIPT, ProtocolNodeType.OUTPUT},
            "sequence_model_required_node_combination_missing")
        tool = next(node for node in definition.nodes if node.node_type == ProtocolNodeType.TOOL)
        self.check(tool.interface_ref is not None and tool.interface_ref.kind == ProtocolInterfaceKind.TOOL
            and tool.interface_ref.ref_id == "beichen.tools.authoring.guide", "sequence_model_tool_target_changed")
        script = next(node for node in definition.nodes if node.node_type == ProtocolNodeType.SCRIPT)
        out = next(node for node in definition.nodes if node.node_type == ProtocolNodeType.OUTPUT)
        self.check(definition.entry_node == tool.node_id and len(definition.bindings) == 2
            and {(edge.from_node, edge.to_node) for edge in definition.bindings}
            == {(tool.node_id, script.node_id), (script.node_id, out.node_id)}, "sequence_model_business_order_changed")

    def _approved_operations(self, stages, run_id):
        selected = {name: stages["sequence_authoring_" + name] for name in _CANDIDATE_WRITES}
        path = self.root / "runtime_state/beichen_hub/sequence_authoring.sqlite3"
        with self.readonly(path) as db:
            rows = db.execute("SELECT * FROM sequence_authoring_operations WHERE execution_id IN (?,?,?)",
                tuple(str(selected[name][0].execution_id) for name in selected)).fetchall()
        self.check(len(rows) == 3 and {row["operation"] for row in rows} == _CANDIDATE_WRITES,
            "sequence_original_physical_operations_missing")
        record = self.host.trusted_run(run_id, read_only=True)
        for row in rows:
            proof, request = json.loads(row["approval_json"]), selected[row["operation"]][0]
            self.check(row["status"] == "completed" and proof.get("authority") == "authenticated_beichen_run"
                and proof.get("confirmation_grant") is None and proof.get("beichen_core_enabled") is False
                and all(proof.get(key) == row[key] == getattr(self.host.scope, key)
                    for key in ("workspace_id", "person_id", "auth_session_id", "auth_generation"))
                and proof.get("run_id") == run_id and proof.get("execution_id") == str(request.execution_id)
                and proof.get("root_event_id") == str(record.root_event.event_id)
                and proof.get("trigger_event_id") == str(record.trigger_event.event_id)
                and proof.get("runtime_generation") == self.runtime_generation
                and proof.get("governance_revision") == self.host.governance.status()["governance_revision"]
                and proof.get("tool_call_id") == str(request.tool_call_id) and proof.get("arguments_hash") == request.arguments_hash
                and proof.get("catalog_generation") == request.catalog_generation and proof.get("catalog_hash") == request.catalog_hash,
                "sequence_fabricated_or_foreign_construction_authority")

    def _publication(self, tools, protocol_id, run_id, *, require_invoke=True, accept=None):
        stages = authoring_stages(top_tools(self, tools), protocol_id, self.check, require_invoke=require_invoke)
        saved, validated, tested, published = [stages[name][1].output for name in _STAGES[1:5]]
        candidate_id = saved.get("candidate_id")
        self.check(isinstance(candidate_id, str) and candidate_id not in self.before_candidates
            and all(item.get("candidate_id") == candidate_id for item in (validated, tested, published))
            and validated.get("valid") is True and tested.get("isolated_test") == "passed"
            and tested.get("freeze_ref") == validated.get("freeze_ref")
            and stages[_STAGES[3]][0].arguments.get("freeze_ref") == validated.get("freeze_ref")
            and stages[_STAGES[4]][0].arguments.get("freeze_ref") == validated.get("freeze_ref")
            and published.get("publication_state") == "published" and published.get("activation") == "active",
            "sequence_real_candidate_stages_not_verified")
        model_definition = AbilityProtocol.model_validate(stages[_STAGES[1]][0].arguments["definition"])
        (self._accept_definition if accept is None else accept)(model_definition)
        directory, actual, package, _candidate = self.owner.app.mobile_sequence_authoring._candidate(candidate_id)
        self.check(actual == model_definition and self.owner.app.sequence_protocols.get(protocol_id) == actual,
            "sequence_actual_registry_definition_changed")
        self._approved_operations(stages, run_id)
        with self.readonly(self.root / "runtime_state/beichen_hub/sequence_authoring.sqlite3") as db:
            publication = db.execute("SELECT * FROM sequence_authoring_publications WHERE execution_id=?",
                (str(stages[_STAGES[4]][0].execution_id),)).fetchone()
        self.check(publication is not None and publication["status"] == "completed"
            and publication["candidate_id"] == candidate_id and publication["package_hash"] == package.package_hash,
            "sequence_original_publication_missing")
        frozen, receipt = json.loads(publication["frozen_json"]), json.loads(publication["sandbox_receipt_json"])
        with self.sandbox._lock:
            owned = self.sandbox._evidence.get(receipt.get("receipt_id"))
        self.check(owned is not None and owned.frozen.material_payload() == frozen
            and self.sandbox.verify(receipt["receipt_id"], owned.frozen) == receipt
            and frozen.get("definition") == actual.model_dump(mode="json")
            and frozen.get("freeze_ref") == validated["freeze_ref"] and frozen.get("package_hash") == package.package_hash,
            "sequence_native_owned_test_evidence_missing")
        supplied_files = stages[_STAGES[1]][0].arguments.get("files", [])
        self.check(bool(supplied_files) and {item["path"]: item["content"] for item in frozen["files"]
            if item["path"] in {source["path"] for source in supplied_files}}
            == {item["path"]: item["content"] for item in supplied_files}, "sequence_model_material_not_frozen")
        isolation, test = receipt["isolation"], receipt["test_result"]
        self.check(isolation["uid"] != os.getuid() and isolation["pid"] != os.getpid()
            and isolation["runner_profile"] == RUNNER_PROFILE and test.get("passed") is True
            and type(test.get("tests_run")) is int and test["tests_run"] > 0
            and all(test.get(key) == 0 for key in ("failures", "errors", "skipped", "expected_failures", "unexpected_successes")),
            "sequence_real_isolated_unittest_not_passed")
        manifest = json.loads((directory / "published_manifest.json").read_text(encoding="utf-8"))
        self.check(manifest["approval_ref"] == publication["approval_ref"] and manifest["package_hash"] == package.package_hash
            and manifest["sandbox_check_receipt"] == receipt
            and manifest["static_check_receipt"] == json.loads(publication["static_receipt_json"]),
            "sequence_original_manifest_changed")
        proof = {"candidate_id": candidate_id, "protocol_id": actual.protocol_id, "version": actual.version,
            "package_hash": package.package_hash, "definition_hash": sequence_canonical_hash(actual.model_dump(mode="json")),
            "model_authored_material": True, "model_material_supplied_by_observer": False,
            "original_physical_operation_count": sum(result.status.value == "succeeded"
                and result.llm_name in {"sequence_authoring_" + name for name in _CANDIDATE_WRITES}
                for _request, result, _row in tools),
            "selected_candidate_physical_operation_count": 3,
            "authority": "authenticated_beichen_run", "human_grant_created": False,
            "guide_read_sources": sorted({guide_read_kind(request, result) for request, result, _row in tools
                if guide_read_kind(request, result) is not None}),
            "native_unittest_isolation": isolation, "native_unittest_result": test,
            "original_tool_stages": list(stages)}
        self.publications[protocol_id] = {"definition": actual, "directory": directory, "package": package,
            "stages": stages, "proof": proof}
        return actual, stages, proof

    def _invocation(self, item, inputs):
        request, result, row = item
        self.check(request.arguments == {"protocol_id": self.definition.protocol_id, "input": inputs}
            and result.output.get("status") == "completed" and request.capability_id == "beichen.protocol_registry.invoke"
            and request.side_effect.value == "read"
            and self.owner.app.runtime_state.tool_executions._decode_effect_receipt(row) is None,
            "sequence_canonical_read_completion_invalid")
        with self.readonly(self.owner.app.sequence_runtime.invocation_journal.path) as db:
            rows = db.execute("SELECT * FROM protocol_invocations WHERE protocol_id=? AND parent_operation_id=?",
                (self.definition.protocol_id, str(request.execution_id))).fetchall()
        self.check(len(rows) == 1, "sequence_original_invocation_missing_or_repeated")
        invocation, record = rows[0], self.host.trusted_run(request.run_id, read_only=True)
        caller = json.loads(invocation["caller_binding_json"])
        self.check(invocation["status"] == "completed" and invocation["protocol_version"] == self.definition.version
            and invocation["input_hash"] == sequence_canonical_hash(inputs)
            and result.output.get("invocation_id") == invocation["invocation_id"]
            and caller.get("kind") == "capability_execution" and caller.get("run_id") == request.run_id
            and caller.get("invocation_id") == str(request.invocation_id)
            and caller.get("event_id") == str(record.root_event.event_id)
            and caller.get("runtime_generation") == request.runtime_generation, "sequence_original_parent_unbound")
        return invocation

    def _script_result(self, tools, item, inputs, expected):
        invocation = self._invocation(item, inputs)
        request, result, _row = item
        script = next(node for node in self.definition.nodes if node.node_type == ProtocolNodeType.SCRIPT)
        tool = next(node for node in self.definition.nodes if node.node_type == ProtocolNodeType.TOOL)
        package = self.publications[self.definition.protocol_id]["package"]
        store = self.owner.app.sequence_activation_owner.store
        binding = next((value for value in store.bindings.scripts if type(value) is PublishedIsolatedScriptBinding
            and value.pin == TrustedNodePin.from_protocol(self.definition, script.node_id)), None)
        self.check(binding is not None and binding.service is self.sandbox and binding.package_hash == package.package_hash,
            "sequence_published_native_binding_changed")
        nodes = json.loads(invocation["node_receipts_json"])
        children = [row["receipt"] for row in nodes if isinstance(row.get("receipt"), dict)
            and row["receipt"].get("receipt_type") == "sequence_script_operation"]
        self.check(bool(children) and len({child.get("operation_id") for child in children}) == 1
            and any(child.get("status") == "succeeded" and child.get("result_hash") == sequence_canonical_hash(expected)
                for child in children)
            and all(child.get("parent_operation_id") == str(request.execution_id)
                and child.get("protocol_invocation_id") == invocation["invocation_id"]
                and child.get("protocol_id") == self.definition.protocol_id and child.get("protocol_version") == self.definition.version
                and child.get("protocol_node_id") == script.node_id and child.get("node_attempt") == 1
                and child.get("binding_hash") == binding.spec.binding_hash
                and child.get("source_sha256") == binding.handler.source_sha256
                and child.get("package_hash") == package.package_hash and child.get("runner_profile") == RUNNER_PROFILE
                for child in children), "sequence_original_script_journal_pins_changed")
        tool_receipts = [row["receipt"] for row in nodes if isinstance(row.get("receipt"), dict)
            and row["receipt"].get("receipt_type") == "capability_execution"]
        self.check(len(tool_receipts) == 1, "sequence_original_tool_child_missing_or_repeated")
        child = tool_receipts[0]
        records = [value for value in tools if str(value[0].execution_id) == child.get("execution_id")]
        self.check(len(records) == 1, "sequence_original_tool_child_record_missing")
        tool_request, tool_result, tool_row = records[0]
        caller = self.owner.app.runtime_state.tool_executions._decode_binding(tool_row)
        self.check(child.get("capability_id") == tool_request.capability_id == "beichen.tools.authoring.guide"
            and child.get("status") == "succeeded" and child.get("protocol_node_id") == tool.node_id and child.get("node_attempt") == 1
            and child.get("protocol_invocation_id") == caller.protocol_invocation_id == invocation["invocation_id"]
            and child.get("parent_operation_id") == caller.parent_operation_id == str(request.execution_id)
            and caller.origin_kind.value == "ability_protocol" and caller.protocol_node_id == tool.node_id
            and tool_request.arguments == {} and tool_result.output.get("registry") == "original_beichen_capability_registry"
            and self.owner.app.runtime_state.tool_executions._decode_effect_receipt(tool_row) is None,
            "sequence_original_tool_child_lineage_invalid")
        self.check(any(step.get("output") == expected for step in result.output.get("steps", [])), "sequence_actual_script_output_invalid")
        return {"invocation_id": invocation["invocation_id"], "parent_operation_id": str(request.execution_id),
            "source_sha256": binding.handler.source_sha256, "typed_node_receipts": ["capability_execution", "sequence_script_operation"],
            "original_tool_child_execution_id": str(tool_request.execution_id), "child_receipts_verified": True,
            "node_attempt": 1, "output": expected, "top_level_effect_receipt": False,
            "parent_receipt_contract": "canonical_read_no_top_level_effect"}

    def _completed_run(self, session_id, run_id):
        self.check(self.bound_run == (session_id, run_id), "sequence_owner_run_not_bound")
        self._entry()
        run = self.run_check(self.bridge, session_id, run_id)
        self.check(run["run_status"] != "waiting_for_confirmation", "sequence_unexpected_human_confirmation")
        if run["run_status"] not in _TERMINAL:
            return None, run
        self.check(run["run_status"] == "completed" and run["final_count"] == 1 and run["final_acked"]
            and run["ui_receipt_count"] == 1 and run["final_preview_matches"], "sequence_original_run_or_ui_delivery_failed")
        return self._tools(run_id), run

    def observe(self, session_id, run_id):
        self.check(self.definition is not None and self.proof is None, "sequence_observation_order_invalid")
        tools, run = self._completed_run(session_id, run_id)
        if tools is None:
            return {"verified": False, "completed": False, "run_status": run["run_status"]}
        self.definition, stages, publication = self._publication(tools, self.definition.protocol_id, run_id)
        self.check(any(request.llm_name == _STAGES[0] and result.output.get("installed_script_interfaces")
            == [isolated_python_interface_card().model_dump(mode="json")] for request, result, _row in top_tools(self, tools)),
            "sequence_model_did_not_read_real_script_declaration")
        self.check(self.guard.count > self.calls_before, "sequence_real_model_requests_missing")
        self.proof = {"verified": True, "completed": True, "session_id": session_id, "run_id": run_id,
            **publication, **self._script_result(tools, stages[_STAGES[-1]], {"value": 4}, {"value": 8}),
            "core_enabled": False, "max_requests": None, "request_count": self.guard.count,
            "default_ability_count": 2, "cleanup_required": True, "old_run_restored": False}
        return dict(self.proof)

    def _start_reuse(self):
        self.check(self.proof is not None and self.proof["verified"] is True
            and not self.reuse_pending and self.reuse_proof is None, "sequence_reuse_order_invalid")
        self._entry()
        self.first_run, self.reuse_calls_before = self.bound_run, self.guard.count
        self.bound_run, self.reuse_pending = None, True

    def reuse_begin(self):
        self._start_reuse()
        return {"prompt": "In this new task, discover and invoke the already published capability " + self.definition.protocol_id
            + " using the original canonical tool, input {\"value\":11}; require actual result {\"value\":22}. "
            "Do not create, test or publish any new candidate, and do not replay the earlier Run. After actual invocation completes, "
            "read its lifecycle revision and stop new calls with sequence_authoring_set_enabled(enabled=false, expected_revision). "
            "Only stop this exact test protocol; preserve every version, file and receipt and both built-in guides. "
            "No Workbench, phone, external file, network or credential access. Stop on failure/unknown effect; no retries.",
            "protocol_id": self.definition.protocol_id, "reuse_only": True}

    def _verify_lifecycle(self, tools):
        top = top_tools(self, tools)
        controls = [item for item in top if item[1].llm_name == "sequence_authoring_set_enabled"]
        self.check(len(controls) == len(self.publications)
            and {item[0].arguments.get("protocol_id") for item in controls} == set(self.publications),
            "sequence_cleanup_not_exact_owned_ids")
        proofs = []
        for request, result, row in controls:
            protocol_id, output = request.arguments["protocol_id"], result.output
            publication = self.publications[protocol_id]
            reads = [item for item in top[:top.index((request, result, row))]
                if item[1].llm_name == "sequence_authoring_lifecycle" and item[0].arguments.get("protocol_id") == protocol_id]
            self.check(bool(reads), "sequence_cleanup_revision_not_read")
            heads = [item for item in reads[-1][1].output.get("items", []) if item.get("protocol_id") == protocol_id]
            self.check(len(heads) == 1 and heads[0].get("manageable") is True and heads[0].get("standard") is False
                and request.arguments.get("enabled") is False and request.arguments.get("expected_revision") == heads[0].get("revision")
                and output.get("revision") == heads[0]["revision"] + 1 and output.get("state") == "disabled"
                and output.get("new_calls_allowed") is False and output.get("history_preserved") is True
                and output.get("inflight_policy") == "continue_frozen"
                and output.get("version") == publication["definition"].version
                and output.get("definition_hash") == publication["proof"]["definition_hash"], "sequence_cleanup_cas_result_invalid")
            store = self.owner.app.sequence_activation_owner.store
            with store.lock:
                head = dict(store.heads[protocol_id])
                retained = store.protocols[(protocol_id, output["version"], output["definition_hash"])]
            self.check(head["state"] == "disabled" and head["revision"] == output["revision"]
                and retained == publication["definition"] and publication["directory"].is_dir()
                and not any(item.protocol_id == protocol_id for item in self.owner.app.sequence_protocols.list_protocols()),
                "sequence_cleanup_current_catalog_or_history_invalid")
            with self.readonly(self.root / "runtime_state/beichen_hub/sequence_authoring.sqlite3") as db:
                audit = db.execute("SELECT * FROM sequence_authoring_operations WHERE execution_id=?", (str(request.execution_id),)).fetchone()
                retained_publication = db.execute("SELECT status,package_hash FROM sequence_authoring_publications WHERE candidate_id=?",
                    (publication["proof"]["candidate_id"],)).fetchone()
            authority = json.loads(audit["approval_json"]) if audit else {}
            self.check(audit is not None and audit["status"] == "completed" and audit["operation"] == "set_enabled"
                and authority.get("authority") == "authenticated_beichen_run" and authority.get("run_id") == request.run_id
                and authority.get("execution_id") == str(request.execution_id)
                and authority.get("arguments_hash") == request.arguments_hash and authority.get("confirmation_grant") is None
                and retained_publication is not None and retained_publication["status"] == "completed"
                and retained_publication["package_hash"] == publication["proof"]["package_hash"], "sequence_cleanup_original_audit_missing")
            proofs.append({"protocol_id": protocol_id, "revision": output["revision"], "state": "disabled",
                "execution_id": str(request.execution_id), "history_preserved": True, "files_deleted": False})
        return {"verified": True, "new_calls_stopped": True, "standard_guides_unchanged": True, "items": proofs}

    def reuse_observe(self, session_id, run_id):
        self.check(self.reuse_pending and self.proof is not None and self.reuse_proof is None, "sequence_reuse_observation_order_invalid")
        self.check((session_id, run_id) != self.first_run and session_id != self.first_run[0] and run_id != self.first_run[1],
            "sequence_reuse_not_new_task")
        tools, run = self._completed_run(session_id, run_id)
        if tools is None:
            return {"verified": False, "completed": False, "run_status": run["run_status"]}
        self.check(not any(item[1].llm_name in _STAGES[1:5] for item in tools), "sequence_reuse_recreated_candidate")
        invokes = [item for item in top_tools(self, tools) if item[1].llm_name == _STAGES[-1]]
        self.check(len(invokes) == 1, "sequence_reuse_invocation_missing_or_repeated")
        execution = self._script_result(tools, invokes[0], {"value": 11}, {"value": 22})
        first_control = next(index for index, item in enumerate(tools) if item[1].llm_name == "sequence_authoring_set_enabled")
        self.check(tools.index(invokes[0]) < first_control, "sequence_cleanup_before_reuse_completion")
        cleanup = self._verify_lifecycle(tools)
        self.check(self.guard.count > self.reuse_calls_before, "sequence_reuse_real_model_missing")
        self.reuse_proof = {"verified": True, "completed": True, "session_id": session_id, "run_id": run_id,
            "different_task": True, "candidate_recreated": False, "package_hash": self.proof["package_hash"],
            **execution, "cleanup": cleanup, "request_count": self.guard.count, "original_final_ui_ack": True}
        return dict(self.reuse_proof)

    def snapshot(self):
        return {"protocol_ids": sorted(self.publications) or ([] if self.definition is None else [self.definition.protocol_id]),
            "first_run": self.bound_run if not self.reuse_pending else getattr(self, "first_run", None),
            "execution_proof": self.proof, "cross_run_reuse": self.reuse_proof,
            "pending_cleanup": self.reuse_proof is None, "automatic_retry": False,
            "observer_deleted_history": False}

    def finish(self):
        self.check(self.proof is not None and self.proof.get("verified") is True, "sequence_proof_not_verified")
        self.check(self.reuse_proof is not None and self.reuse_proof.get("verified") is True, "sequence_cross_run_reuse_not_verified")
        self._entry()
        health = self.sandbox.health()
        self.check(health["active_native_leases"] == health["active_script_owner_leases"] == 0
            and self.guard.count == self.reuse_proof["request_count"], "sequence_native_owner_or_batch_not_quiet")
        return {**self.proof, "cross_run_reuse": dict(self.reuse_proof), "cleanup_required": False,
            "lifecycle_removal_available": True, "request_count": self.guard.count}


def create_registered_sequence_probe(bridge, registered_namespace):
    return RegisteredSequenceProbe(bridge, registered_namespace)
