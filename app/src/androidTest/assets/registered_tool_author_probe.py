"""Registered-device ordinary-tool authoring and separate-Run reuse evidence.

The model supplies every candidate byte through the eight original author tools.
This observer only reads authoritative rows and native evidence; no provider write.
"""
import json
import os

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError as SchemaValidationError
from pydantic import ValidationError

from core.beichen_hub.contracts import canonical_json_hash
from core.beichen_hub.errors import HUB_CAPABILITY_ARGUMENTS_INVALID
from mobile_beichen_tool_authoring import BeichenToolAuthoringError, BeichenToolCandidate, _AuthorGuard, _AuthorHandler
from registered_sequence_probe import (
    RegisteredSequenceProbe, _READ_TOOLS, _definition, original_tools, top_tools,
)


_AUTHOR = tuple("beichen_tools_" + operation for operation in (
    "guide", "save_candidate", "validate_candidate", "test_candidate", "register_candidate"))
_CONTROL = frozenset({"beichen_tools_inspect_candidate", "beichen_tools_read_registration",
    "beichen_tools_set_registration_enabled"})


class RegisteredToolAuthorProbe(RegisteredSequenceProbe):
    def begin(self):
        self.check(self.definition is None, "tool_author_probe_already_begun")
        token = self.state["token"].replace("-", "")
        self.package_id = "personal.acceptance.tools.r" + token
        self.capability_id, self.llm_name = self.package_id + ".double", "probe_double_" + token
        self._prepare_catalog(_definition("android.acceptance.tool_author.r" + token))
        path = self.root / "runtime_state/beichen_hub/local_tool_authoring.sqlite3"
        if path.exists():
            with self.readonly(path) as db:
                existing = db.execute("SELECT 1 FROM tool_candidates WHERE package_id=? LIMIT 1", (self.package_id,)).fetchone()
            self.check(existing is None, "tool_author_test_package_collision")
        prompt = ("Read the real beichen_tools_guide and discover/describe its original authoring tools before using them. "
            "Create one ordinary reusable pure-calculation tool, not an ability protocol or Workbench package. "
            "Use package_id " + self.package_id + ", capability_id " + self.capability_id + ", llm_name " + self.llm_name
            + " and version 1.0.0. Input is {value: integer}; output is {value: twice that integer}. "
            "Design the original definition/binding yourself from the guide, write your own UTF-8 isolated Python source, "
            "real unittest including zero/negative cases, and actual per-tool test cases. No source or candidate has been supplied. "
            "Save, validate, genuinely test, then register the new candidate using the original tools. "
            "Describe the registered tool and call it in this same task with {\"value\":4}; require actual {\"value\":8}. "
            "Keep it enabled for a later independent task and report its exact IDs. Core is off: this authenticated Run can "
            "decide local construction, but has no automatic phone, network, external-file, MCP or credential permission. "
            "Do not create a protocol, modify old packages, use Workbench, direct SQL, compatibility aliases or invent receipts. "
            "Original current-thread ledger bookkeeping is allowed. A completed isolated test_state=failed is feedback: "
            "save a fresh corrected candidate, never replay the failed candidate. Stop on unknown effects or unavailable authority.")
        return {"prompt": prompt, "package_id": self.package_id, "capability_id": self.capability_id,
            "llm_name": self.llm_name, "core_enabled": False, "max_requests": None, "cleanup_required": True}

    def _tools(self, run_id):
        return original_tools(self, run_id, allowed=_READ_TOOLS | frozenset(_AUTHOR) | _CONTROL | {self.llm_name},
            undispatched_no_effect=self._check_undispatched_author_choice)

    def _check_undispatched_author_choice(self, request, result, row, repository):
        if (row["status"] != "completed" or row["effect_stage"] != "result_recorded"
                or repository._decode_effect_receipt(row) is not None
                or result.catalog_generation != request.catalog_generation or result.catalog_hash != request.catalog_hash):
            return False
        registry = self.owner.app.capability_registry
        with registry._lock:
            generation = registry._history.get(request.catalog_generation)
            registration = generation.registrations.get(request.capability_id) if generation is not None else None
        if (registration is None or registration.definition.capability_id != request.capability_id
                or registration.definition.llm_name != request.llm_name
                or registration.definition.side_effect != request.side_effect):
            return False
        if request.llm_name == "beichen_explore_package":
            return (request.capability_id == "beichen.explore.package" and request.side_effect.value == "read"
                and result.status.value == "failed" and result.error_code == "HUB-CAPABILITY-UNKNOWN")
        provider = self.owner.app.mobile_beichen_tool_authoring
        operation = {"beichen_tools_save_candidate": "save_candidate",
            "beichen_tools_register_candidate": "register_candidate"}.get(request.llm_name)
        if (operation is None or request.capability_id != provider.definitions[operation].capability_id
                or request.side_effect.value != "write" or not isinstance(registration.guard, _AuthorGuard)
                or not isinstance(registration.handler, _AuthorHandler)
                or registration.guard.provider is not provider or registration.handler.provider is not provider
                or registration.handler.operation != operation
                or registration.definition != provider.definitions[operation]):
            return False
        grant = repository._decode_invocation_grant(row)
        # The actual model executor reserves D3 before checking this non-foundational tool's arguments.
        if (grant is None or grant.definition_hash != registration.definition.definition_hash
                or any(getattr(grant, name) != getattr(request, name) for name in (
                    "capability_id", "llm_name", "run_id", "invocation_id", "catalog_generation", "catalog_hash"))):
            return False
        if operation == "register_candidate":
            # Only the original guard can return DENIED; a handler's CAS race remains FAILED/uncertain.
            if (result.status.value != "denied" or result.error_code != "mobile.beichen.tools.registration_revision_conflict"
                    or not Draft202012Validator(registration.definition.input_schema).is_valid(request.arguments)
                    or request.arguments_hash != canonical_json_hash(request.arguments)
                    or provider.host.scope != provider.scope):
                return False
            try:
                candidate, _ = provider._candidate(request.arguments["candidate_id"])
            except Exception:
                return False
            return candidate.package.package_id == self.package_id
        material = request.arguments.get("candidate")
        package = material.get("package") if isinstance(material, dict) else None
        if not isinstance(package, dict) or package.get("package_id") != self.package_id:
            return False
        if not Draft202012Validator(registration.definition.input_schema).is_valid(request.arguments):
            return result.status.value == "failed" and result.error_code == HUB_CAPABILITY_ARGUMENTS_INVALID
        try:
            BeichenToolCandidate.model_validate(request.arguments["candidate"])
        except BeichenToolAuthoringError as error:
            code = error.code
        except (ValidationError, SchemaError, SchemaValidationError, ValueError, TypeError):
            code = HUB_CAPABILITY_ARGUMENTS_INVALID
        else:
            return False
        return result.status.value == "denied" and result.error_code == code

    def _write_receipt(self, item):
        request, result, row = item
        receipt = self.owner.app.runtime_state.tool_executions._decode_effect_receipt(row)
        self.check(request.side_effect.value == "write" and receipt is not None
            and receipt.owner_id == "beichen.local_tool_author"
            and receipt.effect_identity == str(request.execution_id)
            and receipt.result_hash == canonical_json_hash(result.output), "tool_author_original_write_receipt_invalid")
        return str(request.execution_id)

    def _actual_tool(self, tools, inputs, expected):
        selected = [item for item in top_tools(self, tools) if item[1].llm_name == self.llm_name]
        self.check(len(selected) == 1, "tool_author_actual_invocation_missing_or_repeated")
        request, result, row = selected[0]
        repository = self.owner.app.runtime_state.tool_executions
        grant = repository._decode_invocation_grant(row)
        self.check(request.capability_id == self.capability_id and request.arguments == inputs and result.output == expected
            and request.side_effect.value == "none" and repository._decode_effect_receipt(row) is None
            and grant is not None and grant.capability_id == self.capability_id
            and grant.llm_name == request.llm_name and grant.run_id == request.run_id
            and grant.invocation_id == request.invocation_id and grant.catalog_generation == request.catalog_generation
            and grant.catalog_hash == request.catalog_hash, "tool_author_actual_tool_result_or_d3_grant_invalid")
        with self.owner.app.capability_registry._lock:
            registration = self.owner.app.capability_registry._history[request.catalog_generation].registrations[self.capability_id]
        self.check(registration.definition == self.candidate.tools[0].definition
            and registration.handler.candidate_id == self.candidate_id
            and grant.definition_hash == registration.definition.definition_hash, "tool_author_actual_frozen_binding_changed")
        return {"execution_id": str(request.execution_id), "invocation_id": str(request.invocation_id),
            "definition_hash": registration.definition.definition_hash, "actual_d3_grant": True,
            "output": expected, "top_level_effect_receipt": False}

    def _candidate_contract_read(self, top, guide_item, saved_item):
        guide = guide_item[1].output
        self.check(guide.get("registry") == "original_beichen_capability_registry"
            and guide.get("protocol_registry") == "separate" and guide.get("section") == "workflow"
            and guide.get("execution_bindings") == ["isolated_python", "owner"]
            and guide.get("read_options", {}).get("candidate_contract") == {"tool": "beichen_describe_capability",
                "arguments": {"name": "beichen_tools_save_candidate", "target_kind": "tool"}},
            "tool_author_real_guide_not_read")
        request = saved_item[0]
        registry = self.owner.app.capability_registry
        with registry._lock:
            definition = registry._history[request.catalog_generation].registrations[request.capability_id].definition
        self.check(definition.llm_name == "beichen_tools_save_candidate", "tool_author_save_definition_changed")
        descriptions = [item for item in top[:top.index(saved_item)]
            if item[1].llm_name == "beichen_describe_capability"
            and item[0].arguments.get("name") in {definition.capability_id, definition.llm_name}
            and item[0].arguments.get("target_kind", "tool") == "tool"
            and isinstance(item[1].output, dict)
            and item[1].output.get("target_kind") == "tool" and item[1].output.get("target_id") == definition.capability_id
            and item[1].output.get("definition", {}).get("capability_id") == definition.capability_id
            and item[1].output.get("definition", {}).get("llm_name") == definition.llm_name
            and item[1].output.get("definition", {}).get("input_schema") == definition.input_schema]
        self.check(bool(descriptions), "tool_author_candidate_contract_not_read_before_save")
        return {"candidate_contract_read": True, "candidate_contract_execution_id": str(descriptions[0][0].execution_id),
            "candidate_contract_definition_hash": definition.definition_hash}

    def _author_stages(self, top):
        registrations = [item for item in top if item[1].llm_name == _AUTHOR[-1]
            and item[1].status.value == "succeeded"]
        self.check(len(registrations) == 1, "tool_author_required_stage_missing_or_repeated")
        candidate_id = getattr(registrations[0][0], "arguments", {}).get("candidate_id")
        self.check(isinstance(candidate_id, str), "tool_author_required_stage_missing_or_repeated")
        stages = {}
        for name in _AUTHOR:
            matches = [item for item in top if item[1].llm_name == name and item[1].status.value == "succeeded"]
            if name == _AUTHOR[0]:
                matches = [item for item in matches if item[1].output.get("section") == "workflow"]
            elif name != _AUTHOR[-1]:
                matches = [item for item in matches if item[1].output.get("candidate_id") == candidate_id]
                if name == _AUTHOR[3]:
                    matches = [item for item in matches if item[1].output.get("test_state") == "passed"]
            self.check(bool(matches) if name == _AUTHOR[0] else len(matches) == 1, "tool_author_required_stage_missing_or_repeated")
            stages[name] = matches[0]
        return stages

    def observe(self, session_id, run_id):
        self.check(self.proof is None, "tool_author_observation_order_invalid")
        tools, run = self._completed_run(session_id, run_id)
        if tools is None:
            return {"verified": False, "completed": False, "run_status": run["run_status"]}
        top = top_tools(self, tools)
        stages = self._author_stages(top)
        positions = [top.index(stages[name]) for name in _AUTHOR]
        self.check(positions == sorted(positions), "tool_author_original_stage_order_invalid")
        contract_read = self._candidate_contract_read(top, stages[_AUTHOR[0]], stages[_AUTHOR[1]])
        candidate = BeichenToolCandidate.model_validate(stages[_AUTHOR[1]][0].arguments["candidate"])
        self.check(candidate.package.package_id == self.package_id and candidate.version == "1.0.0"
            and len(candidate.tools) == 1 and candidate.tools[0].definition.capability_id == self.capability_id
            and candidate.tools[0].definition.llm_name == self.llm_name
            and candidate.tools[0].binding.kind == "isolated_python", "tool_author_model_candidate_scope_invalid")
        saved, validated, tested, registered = [stages[name][1].output for name in _AUTHOR[1:]]
        self.candidate_id, self.candidate = saved.get("candidate_id"), candidate
        self.check(isinstance(self.candidate_id, str) and validated.get("candidate_id") == tested.get("candidate_id") == self.candidate_id
            and validated.get("valid") is True and validated.get("frozen") is True and tested.get("test_state") == "passed"
            and tested.get("tools_covered") == registered.get("tool_ids") == [self.capability_id]
            and registered.get("package_id") == self.package_id and registered.get("version") == candidate.version
            and registered.get("state") == "registered" and registered.get("enabled") is True
            and registered.get("catalog_loaded") is True and registered.get("revision") == 1,
            "tool_author_real_candidate_stages_invalid")
        writes = [self._write_receipt(stages[name]) for name in (_AUTHOR[1], _AUTHOR[3], _AUTHOR[4])]
        path = self.root / "runtime_state/beichen_hub/local_tool_authoring.sqlite3"
        with self.readonly(path) as db:
            material = db.execute("SELECT * FROM tool_candidates WHERE candidate_id=?", (self.candidate_id,)).fetchone()
            test = db.execute("SELECT * FROM tool_tests WHERE candidate_id=?", (self.candidate_id,)).fetchone()
            registration = db.execute("SELECT * FROM tool_registrations WHERE candidate_id=?", (self.candidate_id,)).fetchone()
            head = db.execute("SELECT * FROM tool_heads WHERE package_id=?", (self.package_id,)).fetchone()
        self.check(material is not None and material["validated"] == 1
            and json.loads(material["payload_json"]) == candidate.model_dump(mode="json")
            and material["payload_hash"] == canonical_json_hash({"candidate": candidate.model_dump(mode="json"),
                "owner_pins": json.loads(material["owner_pins_json"])})
            and material["workspace_id"] == self.host.scope.workspace_id and material["person_id"] == self.host.scope.person_id
            and material["operation_id"] == writes[0], "tool_author_model_material_not_frozen")
        self.check(test is not None and test["state"] == "passed" and test["execution_id"] == writes[1]
            and registration is not None and registration["state"] == "completed" and registration["execution_id"] == writes[2]
            and registration["registration_id"] == registered["registration_id"] and head is not None
            and head["candidate_id"] == self.candidate_id and head["enabled"] == 1 and head["revision"] == 1,
            "tool_author_original_registration_missing")
        evidence = json.loads(test["evidence_json"])
        native = evidence["native_tests"]
        self.check(evidence["run_id"] == run_id and evidence["parent_execution_id"] == writes[1]
            and evidence["summary"] == tested and native.get("isolated") is True
            and native.get("internet_permission") is False and native.get("microphone_permission") is False
            and native.get("runner_profile") == "signed_apk_v1" and native.get("uid") != os.getuid()
            and native.get("pid") != os.getpid() and native["result"].get("passed") is True
            and native["result"].get("tests_run", 0) > 0
            and all(native["result"].get(key) == 0 for key in ("failures", "errors", "skipped", "expected_failures", "unexpected_successes"))
            and len(evidence["tool_cases"]) == len(candidate.test_cases), "tool_author_native_test_evidence_invalid")
        for case, actual in zip(candidate.test_cases, evidence["tool_cases"]):
            self.check(actual["capability_id"] == case.capability_id and actual["effect_receipt"] is None
                and (case.expected_output is None or actual["output"] == case.expected_output), "tool_author_actual_test_case_invalid")
        invocation = self._actual_tool(tools, {"value": 4}, {"value": 8})
        self.check(top.index(stages[_AUTHOR[4]]) < next(index for index, item in enumerate(top)
            if item[1].llm_name == self.llm_name), "tool_author_call_before_registration")
        self.check(self.guard.count > self.calls_before, "tool_author_real_model_requests_missing")
        self.proof = {"verified": True, "completed": True, "session_id": session_id, "run_id": run_id,
            "package_id": self.package_id, "capability_id": self.capability_id, "candidate_id": self.candidate_id,
            "version": candidate.version, "revision": 1, "registration_id": registered["registration_id"],
            "model_authored_material": True, "model_material_supplied_by_observer": False,
            "guide_read": True, **contract_read, "original_tool_stages": list(_AUTHOR), "original_write_receipts": writes,
            "native_unittest_result": native["result"], "native_unittest_isolation": {key: native[key] for key in ("uid", "pid", "runner_profile")},
            "actual_tool_cases_run": len(evidence["tool_cases"]), "ordinary_tool_registry": True, "ability_protocol_created": False,
            "core_enabled": False, "max_requests": None, "request_count": self.guard.count, **invocation, "cleanup_required": True}
        return dict(self.proof)

    def reuse_begin(self):
        self._start_reuse()
        return {"prompt": "In this new independent task, discover/describe and call the already registered ordinary tool "
            + self.capability_id + " with {\"value\":11}; require real output {\"value\":22}. "
            "Do not save, test, register or replace any candidate. After the real call completes, read_registration for package "
            + self.package_id + " and use its returned expected revision to set_registration_enabled(enabled=false). "
            "Only disable this exact test package, keep its versions/tests/receipts and all pre-existing tools unchanged. "
            "No ability protocol, Workbench, phone, network, external file or credential access. Stop on failure/unknown effect; no replay.",
            "package_id": self.package_id, "reuse_only": True}

    def reuse_observe(self, session_id, run_id):
        self.check(self.reuse_pending and self.reuse_proof is None and session_id != self.first_run[0] and run_id != self.first_run[1],
            "tool_author_reuse_not_new_task")
        tools, run = self._completed_run(session_id, run_id)
        if tools is None:
            return {"verified": False, "completed": False, "run_status": run["run_status"]}
        self.check(not any(item[1].llm_name in _AUTHOR[1:] for item in tools), "tool_author_reuse_recreated_candidate")
        invocation = self._actual_tool(tools, {"value": 11}, {"value": 22})
        top = top_tools(self, tools)
        controls = [item for item in top if item[1].llm_name == "beichen_tools_set_registration_enabled"]
        self.check(len(controls) == 1, "tool_author_cleanup_control_missing_or_repeated")
        request, result, _row = controls[0]
        control_index = top.index(controls[0])
        reads = [item for item in top[:control_index] if item[1].llm_name == "beichen_tools_read_registration"]
        self.check(bool(reads) and reads[-1][0].arguments == {"package_id": self.package_id}
            and reads[-1][1].output.get("candidate_id") == self.candidate_id
            and request.arguments == {"package_id": self.package_id, "enabled": False,
                "expected_revision": reads[-1][1].output.get("revision")}
            and result.output.get("enabled") is False and result.output.get("state") == "disabled"
            and result.output.get("catalog_loaded") is False
            and result.output.get("revision") == reads[-1][1].output["revision"] + 1
            and next(index for index, item in enumerate(top) if item[1].llm_name == self.llm_name) < control_index,
            "tool_author_cleanup_cas_or_order_invalid")
        control_id = self._write_receipt(controls[0])
        with self.readonly(self.root / "runtime_state/beichen_hub/local_tool_authoring.sqlite3") as db:
            head = db.execute("SELECT * FROM tool_heads WHERE package_id=?", (self.package_id,)).fetchone()
            registration = db.execute("SELECT state FROM tool_registrations WHERE candidate_id=?", (self.candidate_id,)).fetchone()
            test = db.execute("SELECT state FROM tool_tests WHERE candidate_id=?", (self.candidate_id,)).fetchone()
            candidate = db.execute("SELECT payload_json FROM tool_candidates WHERE candidate_id=?", (self.candidate_id,)).fetchone()
        visible = self.owner.app.capability_registry.inspection_snapshot()["tools"]
        self.check(head is not None and head["enabled"] == 0 and head["control_state"] == "completed"
            and head["control_execution_id"] == control_id and head["revision"] == result.output["revision"]
            and registration is not None and registration["state"] == "completed" and test is not None and test["state"] == "passed"
            and candidate is not None and json.loads(candidate["payload_json"]) == self.candidate.model_dump(mode="json")
            and all(item["capability_id"] != self.capability_id for item in visible), "tool_author_cleanup_history_or_catalog_invalid")
        self.check(self.guard.count > self.reuse_calls_before, "tool_author_reuse_real_model_missing")
        self.reuse_proof = {"verified": True, "completed": True, "session_id": session_id, "run_id": run_id,
            "different_task": True, "candidate_recreated": False, "candidate_id": self.candidate_id, **invocation,
            "request_count": self.guard.count, "original_final_ui_ack": True,
            "cleanup": {"verified": True, "package_id": self.package_id, "revision": result.output["revision"],
                "control_execution_id": control_id, "new_calls_stopped": True, "history_preserved": True, "files_deleted": False}}
        return dict(self.reuse_proof)

    def snapshot(self):
        return {"package_id": getattr(self, "package_id", None), "capability_id": getattr(self, "capability_id", None),
            "candidate_id": getattr(self, "candidate_id", None), "execution_proof": self.proof,
            "cross_run_reuse": self.reuse_proof, "pending_cleanup": self.reuse_proof is None,
            "observer_deleted_history": False, "automatic_retry": False}

    def finish(self):
        result = super().finish()
        result.pop("lifecycle_removal_available", None)
        return {**result, "registration_disable_available": True, "ordinary_tool_registry": True}


def create_registered_tool_author_probe(bridge, namespace):
    return RegisteredToolAuthorProbe(bridge, namespace)
