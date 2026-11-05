"""Passive original FRONTEND -> nested PROTOCOL -> LLM_STEP device evidence."""
import json
import re

from jsonschema import Draft202012Validator
from core.beichen_hub.contracts import (
    AbilityProtocol, AgentPendingInput, InteractionKind, ProtocolBinding, ProtocolInterfaceKind,
    ProtocolInterfaceRef, ProtocolNode, ProtocolNodeType, StructuredContentPart, sequence_canonical_hash,
)
from core.beichen_hub.errors import HUB_CAPABILITY_IDEMPOTENCY_CONFLICT
from mobile_sequence_frontend import FRONTEND_REF, frontend_interface_card
from mobile_sequence_frontend_submit import CONSENT_TYPE, SUBMIT_ID, SUBMIT_NAME
from mobile_sequence_llm import MobileBeichenSequenceLlmOwner
from mobile_sequence_management import _projection_delegate
from registered_sequence_probe import (
    RegisteredSequenceProbe, _LEDGER_TOOLS as _HARNESS_TOOLS, _LIFECYCLE, _READ_TOOLS, _STAGES, _TERMINAL,
    authoring_stages, original_tools, top_tools,
)


_SCHEMA = {"type": "object", "properties": {"topic": {"type": "string", "minLength": 1, "maxLength": 100},
    "minutes": {"type": "integer", "minimum": 5, "maximum": 20}},
    "required": ["topic", "minutes"], "additionalProperties": False}
_QUESTION = "Choose a short reading topic about same-Run FRONTEND continuation and a 5-20 minute reading duration."


def definition(protocol_id):
    """HOST_ONLY fixture and passive identity before Send; never model material."""
    return AbilityProtocol(protocol_id=protocol_id, protocol_name="Registered reading plan", version="1.0.0",
        description="HOST_ONLY reading-plan schema fixture and passive identity, not model publication material.",
        entry_node="question", nodes=[ProtocolNode(node_id="question", node_type=ProtocolNodeType.FRONTEND,
            title="Reading plan", instruction=_QUESTION, interface_ref=ProtocolInterfaceRef(kind=ProtocolInterfaceKind.FRONTEND,
                ref_id=FRONTEND_REF), metadata={"android_frontend_v1": {"response_key": "reading_plan", "expected_format": _SCHEMA}}),
            ProtocolNode(node_id="out", node_type=ProtocolNodeType.OUTPUT, title="Reading plan result")],
        bindings=[ProtocolBinding(from_node="question", to_node="out")])


def files_for(graph):
    """HOST_ONLY contract fixture, not a source generator for device prompts."""
    source = "import json\nCONTRACT = json.loads(" + repr(json.dumps(graph.model_dump(mode="json"), separators=(",", ":"))) + ")\n"
    test = "import unittest\nfrom ..implementation import CONTRACT\nclass FrozenContract(unittest.TestCase):\n    def test_entry(self):\n        self.assertEqual(CONTRACT['entry_node'], 'question')\n"
    return [{"path": "implementation.py", "content": source}, {"path": "tests/test_implementation.py", "content": test}]


def verify_final_ack(run, check):
    check(run["run_status"] == "completed" and run["final_count"] == 1 and run["final_acked"]
        and run["ui_receipt_count"] == 1 and run["final_preview_matches"], "frontend_original_final_ack_missing")


def verify_journal(row, checkpoint, *, completed, check):
    question = checkpoint.get("question_node_id", "question")
    node_ids = checkpoint.get("node_ids", ["question", "out"])
    check(row["invocation_id"] == checkpoint["invocation_id"] and row["protocol_id"] == checkpoint["protocol_id"]
        and row["protocol_version"] == checkpoint.get("version", "1.0.0")
        and row["parent_operation_id"] == checkpoint["parent_operation_id"]
        and json.loads(row["caller_binding_json"]).get("run_id") == checkpoint["run_id"], "frontend_original_journal_binding_changed")
    nodes = json.loads(row["node_receipts_json"])
    admitted = [item for item in nodes if item["status"] == "admitted"]
    check([item["node_id"] for item in admitted] == (node_ids if completed else [question])
        and all(item["receipt"].get("node_attempt") == 1 for item in admitted), "frontend_node_replayed")
    check(len([item for item in nodes if item["status"] == "waiting_for_input"]) == 1, "frontend_real_wait_not_unique")
    answered = [item for item in nodes if item["node_id"] == question and item["status"] == "completed"]
    if not completed:
        check(row["status"] == "running" and not answered
            and not any(item["status"] in {"input_delegated", "input_rejected"} for item in nodes), "frontend_wait_already_answered_or_delegated")
        return None
    check(row["status"] == "completed" and len(answered) == 1
        and len([item for item in nodes if item["status"] == "input_delegated"]) == 1
        and all(len([item for item in nodes if item["node_id"] == node and item["status"] == "completed"]) == 1 for node in node_ids),
        "frontend_graph_not_completed_once")
    receipt = answered[0]["receipt"]
    check(receipt.get("receipt_type") == "sequence_frontend_input"
        and receipt.get("protocol_invocation_id") == checkpoint["invocation_id"] and receipt.get("protocol_node_id") == question
        and receipt.get("node_attempt") == 1 and receipt.get("parent_operation_id") == checkpoint["parent_operation_id"]
        and receipt.get("interaction_id") == checkpoint["interaction_id"], "frontend_input_receipt_unbound")
    return receipt


def verify_native_consent(record, checkpoint, principal, check):
    check(record.state.run_id == checkpoint["run_id"] and record.root_event.session.session_id == checkpoint["session_id"],
        "frontend_resumed_different_run")
    check(len(record.interaction_events) == 1, "frontend_human_answers_or_duplicate_consent_present")
    event = record.interaction_events[0]
    payload = event.payload
    check(event.source.adapter == "native_frontend" and event.actor.kind.value == "user" and event.actor.external_id == principal
        and event.session.session_id == checkpoint["session_id"]
        and event.source.metadata.get("beichen_trusted_host_scope") == record.root_event.source.metadata.get("beichen_trusted_host_scope")
        and payload.run_id == checkpoint["run_id"] and payload.interaction_kind == InteractionKind.INPUT
        and payload.interaction_id == checkpoint["interaction_id"] and payload.decision is None and len(payload.content) == 1
        and isinstance(payload.content[0], StructuredContentPart) and payload.content[0].content_type == CONSENT_TYPE,
        "frontend_native_consent_missing")
    consent = payload.content[0].data
    check(consent.get("action") == "authorize_beichen_for_current_question"
        and consent.get("interaction_id") == checkpoint["interaction_id"]
        and consent.get("sequence_invocation_id") == checkpoint["invocation_id"]
        and consent.get("expected_format") == checkpoint.get("expected_format", _SCHEMA)
        and consent.get("question") == checkpoint.get("question", _QUESTION)
        and consent.get("answer_capability") == SUBMIT_ID and "value" not in consent, "frontend_consent_misrepresented_as_answer")
    return event


def verify_consent(record, checkpoint, request, result, receipt, principal, auth_generation, check):
    event = verify_native_consent(record, checkpoint, principal, check)
    check(request.arguments.get("authorization_ref") == event.payload.content[0].data.get("authorization_ref"),
        "frontend_consent_misrepresented_as_answer")
    authority = receipt.get("authority", {})
    check(authority.get("kind") == "authorized_beichen_generated_input" and authority.get("consent_event_id") == str(event.event_id)
        and authority.get("interaction_id") == checkpoint["interaction_id"] and authority.get("principal_id") == principal
        and authority.get("auth_generation") == auth_generation and authority.get("model_invocation_id") == str(request.invocation_id)
        and authority.get("submission_execution_id") == str(request.execution_id)
        and type(authority.get("model_generation")) is int and authority.get("model_configuration_revision") is not None
        and result.started_at >= event.occurred_at, "frontend_ai_source_or_consent_authority_unbound")
    Draft202012Validator(checkpoint.get("expected_format", _SCHEMA)).validate(request.arguments.get("value"))
    check(result.output.get("status") == "completed" and result.output.get("invocation_id") == checkpoint["invocation_id"]
        and result.output.get("input_source") == "authorized_beichen_generated_input", "frontend_actual_submission_not_completed")
    titles = checkpoint.get("node_titles", ["Reading plan", "Reading plan result"])
    steps = result.output.get("steps", [])
    expected = [{"title": titles[0], "status": "completed", "output": {"reading_plan": request.arguments["value"]}},
        {"title": titles[0], "status": "visited", "message": "The protocol runtime selected the next node."}]
    if len(titles) == 3:
        child = steps[2].get("output", {}).get("protocol_result", {}) if len(steps) == 5 else {}
        check(child.get("protocol_id") == checkpoint["child_protocol_id"] and child.get("status") == "completed",
            "frontend_generated_value_not_original_graph_output")
        expected.extend([{"title": titles[1], "status": "completed", "output": {"protocol_result": child}},
            {"title": titles[1], "status": "visited", "message": "The protocol runtime selected the next node."}])
    expected.append({"title": titles[-1], "status": "completed", "message": "The protocol runtime reached a terminal node."})
    check(steps == expected,
        "frontend_generated_value_not_original_graph_output")
    return event


class RegisteredFrontendSequenceProbe(RegisteredSequenceProbe):
    def __init__(self, bridge, namespace):
        super().__init__(bridge, namespace)
        self.checkpoint = self.child_definition = None

    def begin(self):
        self.check(self.definition is None, "frontend_probe_already_begun")
        token = self.state["token"]
        self.check(isinstance(token, str) and re.fullmatch(r"[a-f0-9-]{36}", token), "frontend_probe_token_invalid")
        self._prepare_catalog(definition("android.acceptance.frontend.r" + token.replace("-", "")))
        self.child_id = self.definition.protocol_id + ".summary"
        database = self.root / "runtime_state/beichen_hub/sequence_authoring.sqlite3"
        if database.exists():
            with self.readonly(database) as db:
                table = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='sequence_authoring_publications'").fetchone()
                existing = db.execute("SELECT 1 FROM sequence_authoring_publications WHERE protocol_id=? LIMIT 1", (self.child_id,)).fetchone() if table else None
            self.check(existing is None, "frontend_child_protocol_collision")
        prompt = ("Read the real Sequence standard guide and actual installed FRONTEND, PROTOCOL and LLM_STEP owner contracts. "
            "Design and write two small original reusable capabilities yourself; no graph or source is supplied. "
            "First publish child " + self.child_id + " version 1.0.0 containing LLM_STEP then OUTPUT. Its input is reading_plan "
            "with a nonempty topic of at most 100 characters and integer minutes between 5 and 20. The model step must return "
            "the original public report with result_summary containing only JSON of the supplied reading_plan and artifacts=[]. "
            "Then publish parent " + self.definition.protocol_id + " version 1.0.0 containing one native FRONTEND question, "
            "one PROTOCOL call to that exact published child, and OUTPUT. Ask the user for the same topic/minutes object, store it "
            "as reading_plan and pass the actual answer to the child. Choose node IDs, typed bindings, instructions, acceptance "
            "criteria and genuine graph-contract unittest from the real guide; save/validate/native isolated test/publish each. "
            "Invoke only the parent through canonical beichen_protocol_registry_invoke with input {} as the only tool call in "
            "that model output. It must wait for the genuine native form. Do not answer or invoke again. The user will click the "
            "existing authorize-Beichen button. Only after that actual consent, describe the named submission capability and "
            "generate/submit the value with its original authorization_ref. Consent is not an answer; final chat text cannot submit. "
            "After same-Run completion, report the actual plan and child result once. Keep both publications active for a separate "
            "later task. Core is off but this real Run may construct; no permissions are created. No Workbench, phone, external "
            "files, network, credentials, direct SQL, aliases or invented receipts. Original ledger bookkeeping is allowed. "
            "Stop on business failure or unknown effect without replay.")
        return {"prompt": prompt, "protocol_id": self.definition.protocol_id, "child_protocol_id": self.child_id,
            "core_enabled": False, "max_requests": None, "cleanup_required": True}

    def _check_interfaces(self, app):
        self.check(app.sequence_interfaces.get(frontend_interface_card().ref()) == frontend_interface_card(),
            "frontend_native_input_interface_missing")

    def _tools(self, run_id):
        tools = original_tools(self, run_id, allowed=_READ_TOOLS | frozenset(_STAGES) | _LIFECYCLE | {SUBMIT_NAME},
            protocol_ids={self.definition.protocol_id}, undispatched_no_effect=self._check_undispatched_legacy_choice)
        repository = self.owner.app.runtime_state.tool_executions
        for request, result, row in tools:
            if result.llm_name == SUBMIT_NAME:
                grant = repository._decode_invocation_grant(row)
                self.check(grant is not None and grant.capability_id == SUBMIT_ID and grant.llm_name == SUBMIT_NAME
                    and grant.run_id == request.run_id and grant.invocation_id == request.invocation_id
                    and grant.catalog_generation == request.catalog_generation and grant.catalog_hash == request.catalog_hash,
                    "frontend_actual_d3_submission_grant_missing")
        return tools

    def _check_undispatched_legacy_choice(self, request, result, row, repository):
        if not (request.llm_name == "beichen_sequence_run_protocol" and request.capability_id == "beichen.sequence.run_protocol"
            and request.arguments == {"protocol_id": self.definition.protocol_id, "input": {}} and result.status.value == "denied"
            and result.error_code == HUB_CAPABILITY_IDEMPOTENCY_CONFLICT and row["effect_stage"] == "result_recorded"
            and repository._decode_invocation_grant(row) is None and repository._decode_effect_receipt(row) is None):
            return False
        with self.readonly(self.owner.app.sequence_runtime.invocation_journal.path) as db:
            effects = db.execute("SELECT invocation_id FROM protocol_invocations WHERE parent_operation_id=? LIMIT 1",
                (str(request.execution_id),)).fetchall()
        self.check(not effects, "frontend_denied_legacy_has_dispatch_evidence")
        return True

    def _accept_child(self, graph):
        self.check(graph.protocol_id == self.child_id and graph.version == "1.0.0" and len(graph.nodes) == 2
            and {node.node_type for node in graph.nodes} == {ProtocolNodeType.LLM_STEP, ProtocolNodeType.OUTPUT},
            "frontend_model_child_node_combination_missing")
        llm = next(node for node in graph.nodes if node.node_type == ProtocolNodeType.LLM_STEP)
        out = next(node for node in graph.nodes if node.node_type == ProtocolNodeType.OUTPUT)
        self.check(graph.entry_node == llm.node_id and len(graph.bindings) == 1
            and graph.bindings[0].from_node == llm.node_id and graph.bindings[0].to_node == out.node_id,
            "frontend_model_child_business_order_invalid")

    def _accept_definition(self, graph):
        self.check(graph.protocol_id == self.definition.protocol_id and graph.version == "1.0.0" and len(graph.nodes) == 3
            and {node.node_type for node in graph.nodes} == {ProtocolNodeType.FRONTEND, ProtocolNodeType.PROTOCOL, ProtocolNodeType.OUTPUT},
            "frontend_model_parent_node_combination_missing")
        question, child, out = [next(node for node in graph.nodes if node.node_type == kind)
            for kind in (ProtocolNodeType.FRONTEND, ProtocolNodeType.PROTOCOL, ProtocolNodeType.OUTPUT)]
        spec = question.metadata.get("android_frontend_v1", {})
        target = child.metadata.get("android_protocol_binding_v1", {})
        self.check(question.interface_ref.ref_id == FRONTEND_REF and spec == {"response_key": "reading_plan", "expected_format": _SCHEMA}
            and target.get("protocol_id") == self.child_id and target.get("version") == self.child_definition.version
            and target.get("input_bindings") == {"reading_plan": {"context_key": "reading_plan"}}
            and graph.entry_node == question.node_id and len(graph.bindings) == 2
            and {(edge.from_node, edge.to_node) for edge in graph.bindings} == {(question.node_id, child.node_id), (child.node_id, out.node_id)},
            "frontend_model_parent_input_or_child_binding_invalid")

    def _journal(self, parent_id):
        with self.readonly(self.owner.app.sequence_runtime.invocation_journal.path) as db:
            rows = db.execute("SELECT * FROM protocol_invocations WHERE protocol_id=? AND parent_operation_id=?",
                (self.definition.protocol_id, parent_id)).fetchall()
        self.check(len(rows) == 1, "frontend_journal_restarted_or_missing")
        return rows[0]

    def observe_consent(self, session_id, run_id):
        self.check(self.checkpoint is not None and (session_id, run_id) == (self.checkpoint["session_id"], self.checkpoint["run_id"]),
            "frontend_consent_observation_order_invalid")
        _owner, host, _sandbox, _guard = self._entry()
        record = host.trusted_run(run_id, read_only=True)
        result = {"run_id": run_id, "session_id": session_id, "interaction_id": self.checkpoint["interaction_id"],
            "run_status": record.state.status.value, "native_consent_accepted": False}
        if not record.interaction_events:
            return result
        event = verify_native_consent(record, self.checkpoint, host.identity.status()["native_principal_id"], self.check)
        return {**result, "native_consent_accepted": True, "consent_event_id": str(event.event_id)}

    def _wait(self, tools, session_id, run_id, record, run, *, reuse):
        if not reuse:
            self.child_definition, _stages, _proof = self._publication(tools, self.child_id, run_id,
                require_invoke=False, accept=self._accept_child)
            self.definition, _stages, _proof = self._publication(tools, self.definition.protocol_id, run_id)
        else:
            self.check(not any(item[1].llm_name in _STAGES[1:5] for item in tools), "frontend_reuse_recreated_candidate")
        invokes = [item for item in top_tools(self, tools) if item[1].llm_name == _STAGES[-1]]
        self.check(len(invokes) == 1, "frontend_admission_missing_or_repeated")
        request, result, row = invokes[0]
        self.check(request.arguments == {"protocol_id": self.definition.protocol_id, "input": {}}
            and result.output.get("status") == "waiting_for_input"
            and self.owner.app.runtime_state.tool_executions._decode_effect_receipt(row) is None, "frontend_read_admission_not_real_wait")
        question, child, out = [next(node for node in self.definition.nodes if node.node_type == kind)
            for kind in (ProtocolNodeType.FRONTEND, ProtocolNodeType.PROTOCOL, ProtocolNodeType.OUTPUT)]
        pending = self.owner.app.runtime_state.agent_sessions.get(run_id).pending
        actual = record.state.pending_interaction
        self.check(isinstance(pending, AgentPendingInput) and actual == pending.interaction and pending.tool_result == result
            and actual.kind == InteractionKind.INPUT and actual.prompt == question.instruction and actual.expected_format == _SCHEMA
            and actual.metadata.get("mobile_sequence_delegate_available") is True
            and actual.metadata.get("sequence_invocation_id") == result.output.get("invocation_id")
            and actual.metadata.get("sequence_input_node_id") == question.node_id
            and actual.metadata.get("sequence_input_invocation_id") == result.output.get("invocation_id")
            and actual.metadata.get("parent_operation_id") == str(request.execution_id)
            and not record.interaction_events and run["final_count"] == 0, "frontend_original_native_pending_input_missing")
        self.checkpoint = {"run_id": run_id, "session_id": session_id, "protocol_id": self.definition.protocol_id,
            "version": self.definition.version, "interaction_id": actual.interaction_id, "invocation_id": result.output["invocation_id"],
            "parent_operation_id": str(request.execution_id), "wait_request_count": self.guard.count,
            "question_node_id": question.node_id, "node_ids": [question.node_id, child.node_id, out.node_id],
            "node_titles": [question.title, child.title, out.title], "child_protocol_id": self.child_id,
            "question": actual.prompt, "expected_format": actual.expected_format}
        verify_journal(self._journal(self.checkpoint["parent_operation_id"]), self.checkpoint, completed=False, check=self.check)
        return {**self.checkpoint, "verified": False, "awaiting_native_consent": True}
    def _extra_execution(self, parent_row, value, projection):
        checkpoint = self.checkpoint
        receipts = [item["receipt"] for item in json.loads(parent_row["node_receipts_json"]) if isinstance(item.get("receipt"), dict)]
        children = [receipt for receipt in receipts if receipt.get("receipt_type") == "sequence_protocol_operation"]
        self.check(len(children) == 1, "frontend_nested_child_missing_or_repeated")
        child = children[0]
        child_proof = self.publications[self.child_id]["proof"]
        self.check(child.get("status") == "completed" and child.get("parent_operation_id") == checkpoint["parent_operation_id"]
            and child.get("protocol_invocation_id") == checkpoint["invocation_id"] and child.get("node_attempt") == 1
            and child.get("child_protocol_id") == self.child_id and child.get("child_protocol_version") == self.child_definition.version
            and child.get("child_definition_hash") == child_proof["definition_hash"]
            and child.get("child_package_hash") == child_proof["package_hash"], "frontend_nested_frozen_child_pins_invalid")
        with self.readonly(self.owner.app.sequence_runtime.invocation_journal.path) as db:
            row = db.execute("SELECT * FROM protocol_invocations WHERE invocation_id=?", (child["child_invocation_id"],)).fetchone()
        self.check(row is not None and row["status"] == "completed" and row["protocol_id"] == self.child_id
            and row["protocol_version"] == self.child_definition.version and row["parent_operation_id"] == checkpoint["parent_operation_id"]
            and row["input_hash"] == sequence_canonical_hash({"reading_plan": value}), "frontend_child_journal_unbound")
        caller = json.loads(row["caller_binding_json"])
        self.check(caller.get("kind") == "nested_protocol" and caller.get("run_id") == checkpoint["run_id"]
            and caller.get("parent_protocol_invocation_id") == checkpoint["invocation_id"]
            and caller.get("parent_protocol_node_id") == checkpoint["node_ids"][1]
            and caller.get("parent_operation_id") == checkpoint["parent_operation_id"]
            and caller.get("published_package_hash") == child_proof["package_hash"], "frontend_child_original_lineage_invalid")
        llm = next(node for node in self.child_definition.nodes if node.node_type == ProtocolNodeType.LLM_STEP)
        node_rows = json.loads(row["node_receipts_json"])
        admitted = [item for item in node_rows if item["status"] == "admitted"]
        self.check(len(admitted) == 2 and len({item["node_id"] for item in admitted}) == 2
            and all(item["receipt"].get("node_attempt") == 1 for item in admitted), "frontend_child_nodes_replayed")
        llm_receipts = [item["receipt"] for item in node_rows if isinstance(item.get("receipt"), dict)
            and item["receipt"].get("receipt_type") == "sequence_llm_step_operation"]
        self.check(bool(llm_receipts) and len({item.get("operation_id") for item in llm_receipts}) == 1
            and any(item.get("status") == "completed" and item.get("physical_terminal") is True for item in llm_receipts)
            and all(item.get("protocol_invocation_id") == row["invocation_id"] and item.get("protocol_node_id") == llm.node_id
                and item.get("node_attempt") == 1 and item.get("parent_operation_id") == checkpoint["parent_operation_id"]
                for item in llm_receipts), "frontend_llm_step_original_receipt_invalid")
        port = _projection_delegate(self.owner.app.sequence_runtime.node_dispatcher._owner_ports[ProtocolNodeType.LLM_STEP])
        self.check(type(port.llm_owner) is MobileBeichenSequenceLlmOwner and port.llm_owner.host is self.host,
            "frontend_independent_model_owner_missing")
        with self.readonly(port.llm_owner.path) as db:
            facts = [(json.loads(item[0]), json.loads(item[1])) for item in db.execute("SELECT identity_json,result_json FROM model_operations")]
        selected = [(identity, result) for identity, result in facts if identity.get("run_id") == checkpoint["run_id"]
            and identity.get("parent_operation_id") == checkpoint["parent_operation_id"]
            and identity.get("operation_id") == llm_receipts[0]["operation_id"]]
        self.check(len(selected) == 1, "frontend_llm_step_operation_missing_or_repeated")
        identity, result = selected[0]
        output = result.get("output", {})
        self.check(identity.get("instruction") == llm.instruction and identity.get("capability_ids") == []
            and identity.get("arguments", {}).get("business_input") == {"reading_plan": value}
            and identity.get("acceptance_contract") == llm.metadata["android_llm_step_v1"]["acceptance_contract"]
            and result.get("status") == "completed" and result.get("committed_at")
            and output.get("artifacts") == [] and json.loads(output.get("result_summary", "null")) == value
            and any(item.get("status") == "completed" and item.get("result_hash") == sequence_canonical_hash(output) for item in llm_receipts),
            "frontend_llm_step_actual_output_or_inputs_invalid")
        nested = projection["steps"][2]["output"]["protocol_result"]
        public_steps = [step for step in nested.get("steps", [])
            if step.get("node_id") == llm.node_id and step.get("outcome") == "completed"]
        message = json.loads(public_steps[0]["message"]) if len(public_steps) == 1 else {}
        self.check({key: item for key, item in message.items() if key != "_node_receipt"} == output,
            "frontend_public_child_report_not_original_model_result")
        return {"verified": True, "child_invocation_id": row["invocation_id"], "child_protocol_id": self.child_id,
            "child_definition_hash": child_proof["definition_hash"], "child_package_hash": child_proof["package_hash"],
            "llm_operation_id": llm_receipts[0]["operation_id"], "same_original_run": True,
            "typed_child_owner_receipts": ["sequence_protocol_operation", "sequence_llm_step_operation"],
            "source": "independent_beichen_llm_gateway", "workbench_required": False, "output": output}

    def _observe(self, session_id, run_id, *, reuse):
        self.check(self.definition is not None and (self.proof is None if not reuse else self.reuse_proof is None),
            "frontend_observation_order_invalid")
        self.check(self.bound_run == (session_id, run_id), "frontend_owner_run_not_bound")
        self._entry()
        run = self.run_check(self.bridge, session_id, run_id)
        self.check(run["run_status"] not in {"failed", "cancelled", "timed_out", "waiting_for_confirmation"}, "frontend_original_run_failed_or_confirming")
        self.check(self.checkpoint is None or (session_id, run_id) == (self.checkpoint["session_id"], self.checkpoint["run_id"]),
            "frontend_observer_run_changed")
        if run["run_status"] not in _TERMINAL | {"waiting_for_input"}:
            return {"verified": False, "awaiting_native_consent": False, "run_status": run["run_status"]}
        record = self.host.trusted_run(run_id, read_only=True)
        if run["run_status"] == "waiting_for_input" and self.checkpoint is not None:
            self.check(record.state.pending_interaction.interaction_id == self.checkpoint["interaction_id"], "frontend_second_wait_not_original_question")
            return {**self.checkpoint, "verified": False, "awaiting_native_consent": True}
        tools = self._tools(run_id)
        if run["run_status"] == "waiting_for_input":
            return self._wait(tools, session_id, run_id, record, run, reuse=reuse)
        self.check(self.checkpoint is not None, "frontend_no_actual_wait_checkpoint")
        verify_final_ack(run, self.check)
        submits = [item for item in top_tools(self, tools) if item[1].llm_name == SUBMIT_NAME]
        invokes = [item for item in top_tools(self, tools) if item[1].llm_name == _STAGES[-1]]
        self.check(len(submits) == len(invokes) == 1 and str(invokes[0][0].execution_id) == self.checkpoint["parent_operation_id"],
            "frontend_submission_or_parent_execution_repeated")
        request, result, _row = submits[0]
        self.check(any(item[1].llm_name == "beichen_describe_capability" and item[0].arguments.get("name") in {SUBMIT_ID, SUBMIT_NAME}
            for item in tools[:tools.index(submits[0])]), "frontend_submission_description_not_read")
        parent = self._journal(self.checkpoint["parent_operation_id"])
        receipt = verify_journal(parent, self.checkpoint, completed=True, check=self.check)
        grant = self.owner.app.runtime_state.tool_executions._decode_invocation_grant(_row)
        self.check(receipt.get("authority", {}).get("model_generation") == grant.model_generation
            and receipt.get("authority", {}).get("model_configuration_revision") == grant.configuration_revision,
            "frontend_submission_model_d3_authority_changed")
        event = verify_consent(record, self.checkpoint, request, result, receipt, self.host.identity.status()["native_principal_id"],
            self.host.scope.auth_generation, self.check)
        extra = self._extra_execution(parent, request.arguments["value"], result.output)
        self.check(self.guard.count > self.checkpoint["wait_request_count"], "frontend_real_model_after_consent_missing")
        proof = {**self.publications[self.definition.protocol_id]["proof"], **self.checkpoint,
            "verified": True, "completed": True, "awaiting_native_consent": False, "core_enabled": False,
            "consent_event_id": str(event.event_id), "input_source": "authorized_beichen_generated_input",
            "submission_execution_id": str(request.execution_id), "output": request.arguments["value"],
            "extra_execution": extra, "node_attempt": 1, "unique_final_ack": True, "outer_read_effect_receipt": False,
            "request_count": self.guard.count, "max_requests": None, "old_run_restored": False, "cleanup_required": True}
        if reuse:
            self.check(session_id != self.first_run[0] and run_id != self.first_run[1]
                and not any(item[1].llm_name in _STAGES[1:5] for item in tools), "frontend_reuse_not_new_task_or_recreated")
            self.check(tools.index(submits[0]) < next(index for index, item in enumerate(tools)
                if item[1].llm_name == "sequence_authoring_set_enabled"), "frontend_cleanup_before_reuse_completion")
            self.reuse_proof = {**proof, "different_task": True, "candidate_recreated": False,
                "child_candidate_recreated": False, "cleanup": self._verify_lifecycle(tools), "original_final_ui_ack": True}
            return dict(self.reuse_proof)
        self.proof = proof
        return dict(proof)

    def observe(self, session_id, run_id):
        return self._observe(session_id, run_id, reuse=False)

    def reuse_begin(self):
        self._start_reuse()
        self.checkpoint = None
        return {"prompt": "In this new independent task invoke existing capability " + self.definition.protocol_id
            + " through the original canonical tool with input {} as the only call. Do not create/test/publish or replace either "
            "parent or child. Wait for the fresh native FRONTEND question. After the user clicks the original authorize button, "
            "describe and use the original submission capability/authorization_ref to provide a topic/minutes answer. "
            "Require the same frozen nested child and LLM_STEP to actually consume that value and return its public report. "
            "After original completion, read lifecycle and stop new calls with set_enabled(enabled=false, expected_revision) only "
            "for " + self.definition.protocol_id + " and " + self.child_id + ". Preserve both publications/files/receipts and the "
            "two built-in guides. No Workbench, phone, external file, network or credential use. Stop on failure/unknown effect; no replay.",
            "protocol_id": self.definition.protocol_id, "child_protocol_id": self.child_id, "reuse_only": True}

    def reuse_observe(self, session_id, run_id):
        self.check(self.reuse_pending, "frontend_reuse_order_invalid")
        return self._observe(session_id, run_id, reuse=True)


def create_registered_frontend_sequence_probe(bridge, namespace):
    return RegisteredFrontendSequenceProbe(bridge, namespace)

