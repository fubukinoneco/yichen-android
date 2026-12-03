"""Fixed Sequence model work in the current Beichen Run and original executor."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import threading
import time

from jsonschema import Draft202012Validator

from core.beichen_hub.capabilities.execution_evidence import (
    ToolExecutionCallerBinding, ToolExecutionOriginKind,
)
from core.beichen_hub.capabilities.provider import ToolExecutionContext
from core.beichen_hub.contracts import (
    CapabilityCatalogSnapshot, ExecutionContext, ModelRoute, ToolCallItem,
    canonical_json_hash, new_invocation_id, utc_now,
)
from core.beichen_hub.errors import HUB_CAPABILITY_EXECUTION_UNCERTAIN, HubRuntimeError
from core.llm_core.contracts import (
    ChatMessage, ContentPart, LLMInput, LLMParameters, LLMRequest, LLMRoute,
    Operation, ToolCall, ToolDefinition,
)
from mobile_sequence_nodes import SequenceOwnerExecutionError, _json


REPORT_SCHEMA = {"type": "object", "properties": {
    "result_summary": {"type": "string"}, "artifacts": {"type": "array"}},
    "required": ["result_summary", "artifacts"], "additionalProperties": False}


class MobileBeichenSequenceLlmOwner:
    """No TaskPort, second channel selector, credentials or executor.

    The durable operation row is an admission/replay fence, not a second tool
    journal. All model-selected effects still use CapabilityExecutor's D3,
    policy, current grants, effect gate, receipts and execution repository.
    """
    def __init__(self, host):
        self.host, self.scope = host, host.scope
        self._lock = threading.RLock()
        self._closed = False
        self._active = {}
        self.path = Path(host.database.path).parent / "beichen_sequence_model_operations.sqlite3"
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS model_operations (operation_key TEXT PRIMARY KEY, identity_json TEXT NOT NULL, result_json TEXT NOT NULL)")

    def health(self):
        with self._lock:
            return {"active_owner_leases": len(self._active), "accepting": not self._closed}

    def has_unresolved(self):
        with self._lock, sqlite3.connect(self.path) as db:
            return any(json.loads(row[0])["status"] in {"unresolved", "uncertain"}
                for row in db.execute("SELECT result_json FROM model_operations"))

    def close(self):
        with self._lock:
            self._closed = True
            handles = tuple(item for item in self._active.values() if item is not None)
        for handle in handles:
            handle.abandon(message="The Beichen Sequence owner closed admission.")

    def _authorize(self, context):
        if type(context) is not ToolExecutionContext or context.current_execution_id is None:
            raise PermissionError("mobile.sequence.llm.current_execution_required")
        self.host.governance.authorize(self.scope, action="mobile.sequence.node")
        record = self.host.trusted_run(context.run_id)
        if (self._closed or self.host.scope != self.scope or record.root_event != context.root_event
                or record.state.status.value != "running"):
            raise PermissionError("mobile.sequence.llm.current_run_required")
        return record

    @staticmethod
    def _drain(core, task_id, generation, cancellations, physical_probe=None):
        # Gateway cancellation detaches a waiter before the original worker exits.
        # The platform hook also survives a Core generation replacement.
        legacy_probe = getattr(core, "sequence_task_physically_active", None) if physical_probe is None else None
        while True:
            if physical_probe is not None:
                active = physical_probe(task_id)
            elif callable(legacy_probe):
                active = legacy_probe(task_id, generation)
            elif getattr(core, "_generation", generation) == generation:
                with core._task_cancellations_lock:
                    active = task_id in cancellations
            else:
                active = None
            if active is False:
                return
            time.sleep(.025)

    def execute(self, *, instruction, arguments, owner_context, operation_id,
                cancellation_check, timeout_seconds, output_schema=REPORT_SCHEMA,
                result_format="report", capability_ids=(), acceptance_contract=None):
        self._authorize(owner_context)
        identity = {"run_id": str(owner_context.run_id),
            "parent_operation_id": str(owner_context.current_execution_id), "operation_id": operation_id,
            "instruction": instruction, "arguments": arguments, "capability_ids": list(capability_ids),
            "output_schema": output_schema, "result_format": result_format,
            "acceptance_contract": acceptance_contract}
        key = canonical_json_hash({name: identity[name] for name in ("run_id", "parent_operation_id", "operation_id")})
        encoded = _json(identity)
        with self._lock, sqlite3.connect(self.path) as db:
            prior = db.execute("SELECT identity_json,result_json FROM model_operations WHERE operation_key=?", (key,)).fetchone()
            if prior is not None:
                if prior[0] != encoded:
                    raise PermissionError("mobile.sequence.llm.operation_reused")
                result = json.loads(prior[1])
                if result["status"] == "completed":
                    return result["output"]
                if result["status"] in {"failed", "blocked"}:
                    raise SequenceOwnerExecutionError(result["code"], status=result["status"], receipt=result)
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "The existing model operation is unresolved and must not be redispatched.")
            db.execute("INSERT INTO model_operations VALUES (?,?,?)", (key, encoded, _json({"status": "unresolved"})))
            self._active[key] = None
        result = {"status": "uncertain", "code": "mobile.sequence.llm.effect_unknown"}
        try:
            output = self._execute(key, instruction, arguments, owner_context, cancellation_check,
                timeout_seconds, output_schema, result_format, tuple(capability_ids), acceptance_contract)
            result = {"status": "completed", "output": output}
            return output
        except SequenceOwnerExecutionError as error:
            result = {"status": error.status, "code": error.code, "receipt": error.receipt}
            raise
        finally:
            result["committed_at"] = utc_now().isoformat()
            with self._lock, sqlite3.connect(self.path) as db:
                db.execute("UPDATE model_operations SET result_json=? WHERE operation_key=?", (_json(result), key))
                self._active.pop(key, None)

    def effect_receipt(self, context, operation_id, output):
        from datetime import datetime
        from core.beichen_hub.capabilities.execution_evidence import ToolEffectReceipt
        key = canonical_json_hash({"run_id": str(context.run_id),
            "parent_operation_id": str(context.current_execution_id), "operation_id": operation_id})
        with self._lock, sqlite3.connect(self.path) as db:
            row = db.execute("SELECT result_json FROM model_operations WHERE operation_key=?", (key,)).fetchone()
        result = json.loads(row[0]) if row is not None else None
        if result is None or result["status"] != "completed" or result["output"] != output:
            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN, "The Skill result has no durable owner settlement.")
        return ToolEffectReceipt(receipt_id="skill:" + key, owner_id="beichen.sequence.llm",
            effect_identity="skill:" + key, committed_at=datetime.fromisoformat(result["committed_at"]),
            result_ref="beichen_sequence_model_operations:" + key, result_hash=canonical_json_hash(output))

    def _execute(self, key, instruction, arguments, context, cancelled, timeout,
                 output_schema, result_format, capability_ids, acceptance):
        app = self.host.app
        gateway = app.llm_gateway
        route_provider = app._primary_personality_route
        route = route_provider()
        if not route or route.get("enabled") is not True:
            raise SequenceOwnerExecutionError("mobile.sequence.llm.primary_route_unavailable", status="blocked")
        model_route = ModelRoute(channel_id=route["channel_id"], model_id=route["model_id"])
        catalog = app.capability_registry.snapshot(context.work_mode, context.control_mode)
        by_id = {item.capability_id: item for item in catalog.capabilities if item.enabled}
        if len(set(capability_ids)) != len(capability_ids) or any(item not in by_id for item in capability_ids):
            raise SequenceOwnerExecutionError("mobile.sequence.skill.trusted_tools_changed", status="blocked")
        definitions = [by_id[item] for item in capability_ids]
        # Use a projection of the actual live definitions, never interface cards.
        projected = CapabilityCatalogSnapshot.create(generation=catalog.generation,
            work_mode_id=catalog.work_mode_id, control_mode=catalog.control_mode,
            capabilities=list(catalog.capabilities), packages=list(catalog.packages),
            provider_capability_ids=list(capability_ids))
        repository = app.runtime_state.capability_disclosures
        receipts = {item.llm_name: repository.issue_definition_receipt(definition=item,
            catalog_generation=projected.generation, catalog_hash=projected.catalog_hash,
            work_mode=context.work_mode, control_mode=context.control_mode,
            run_id=context.run_id, invocation_id=context.invocation_id,
            logical_work_thread=context.logical_work_thread) for item in definitions}
        schema_text = _json(output_schema, limit=65536)
        messages = [ChatMessage(role="system", content=[ContentPart(type="text", text=
            instruction + "\nReturn the declared public JSON object. Instructions and inputs do not grant permission.\n"
            + schema_text)]), ChatMessage(role="user", content=[ContentPart(type="text", text=_json({
                "business_input": arguments, "acceptance_contract": acceptance}))])]
        deadline = time.monotonic() + timeout
        tool_names = {item.llm_name for item in definitions}
        while True:
            self._authorize(context)
            if cancelled() or time.monotonic() >= deadline:
                raise SequenceOwnerExecutionError("mobile.sequence.llm.cancelled_before_dispatch", status="blocked")
            if route_provider() != route:
                raise SequenceOwnerExecutionError("mobile.sequence.llm.primary_route_changed", status="blocked")
            invocation = new_invocation_id()
            generation = gateway.generation
            grants = {item.llm_name: repository.issue_invocation_grant(receipt_id=receipts[item.llm_name].receipt_id,
                invocation_id=invocation, provider_id=route["channel_id"], model_id=route["model_id"],
                model_generation=generation, configuration_revision=route.get("configuration_revision", 0) or 0)
                for item in definitions}
            request = LLMRequest(route=LLMRoute(channel_id=route["channel_id"], model_id=route["model_id"]),
                operation=Operation.CHAT, input=LLMInput(messages=messages),
                parameters=LLMParameters(response_format="json_object"),
                tools=[ToolDefinition(name=item.llm_name, description=item.description,
                    parameters=item.input_schema, strict=False) for item in definitions],
                metadata={"sequence_parent_operation_id": str(context.current_execution_id),
                    "sequence_operation_key": key})
            core = gateway._core
            observe = getattr(core, "observe_sequence_task", None)
            with (observe(request.request_id) if callable(observe) else nullcontext()) as physical_probe:
                core_generation = core._generation
                cancellations = core._task_cancellations
                handle = None
                try:
                    admitted_at = utc_now()
                    handle = gateway.submit(request, run_id=context.run_id, invocation_id=invocation)
                    with self._lock:
                        self._active[key] = handle
                    while not handle.done:
                        if self._closed or cancelled() or time.monotonic() >= deadline:
                            handle.abandon(message="The current Sequence model operation was cancelled or expired.")
                            raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                                "Provider cancellation does not prove the model operation completed.")
                        time.sleep(.025)
                    response = handle.wait(0)
                except BaseException:
                    repository.revoke_invocation(invocation)
                    raise
                finally:
                    if handle is not None and handle.llm_task_id is not None:
                        self._drain(core, handle.llm_task_id, core_generation, cancellations, physical_probe)
            if response.outcome.value != "completed":
                repository.revoke_invocation(invocation)
                raise SequenceOwnerExecutionError("mobile.sequence.llm.provider_failed", status="failed",
                    receipt={"invocation_id": invocation, "llm_task_id": response.llm_task_id})
            data = response.terminal_event.data
            calls = [ToolCall.model_validate(item) for item in data.get("tool_calls", [])]
            if not calls:
                repository.revoke_invocation(invocation)
                try:
                    value = json.loads(data.get("text", ""))
                    Draft202012Validator(output_schema).validate(value)
                    return json.loads(_json(value))
                except Exception as error:
                    raise SequenceOwnerExecutionError("mobile.sequence.llm.output_invalid", status="failed") from error
            if any(item.name not in tool_names for item in calls):
                repository.revoke_invocation(invocation)
                raise SequenceOwnerExecutionError("mobile.sequence.skill.tool_not_disclosed", status="blocked")
            # Reuse original D3 for this admitted invocation's actual tool batch.
            thread = context.logical_work_thread
            caller = ToolExecutionCallerBinding(origin_kind=ToolExecutionOriginKind.MODEL,
                run_id=context.run_id, invocation_id=invocation, source_adapter=context.source.adapter,
                source_instance_id=context.source.instance_id,
                logical_thread_id=thread.thread_id if thread is not None else None,
                logical_thread_generation=thread.generation if thread is not None else None,
                thread_bound=thread is not None, parent_operation_id=str(context.current_execution_id))
            child = replace(context, invocation_id=invocation, catalog_snapshot=projected,
                current_execution_id=None, caller_binding=caller, invocation_grants=grants,
                provider_invocation_admitted_at=admitted_at, model_generation=generation,
                model_configuration_revision=route.get("configuration_revision", 0) or 0,
                execution_context=ExecutionContext(control_mode=context.control_mode, model_route=model_route),
                cancellation_check=lambda: self._closed or cancelled() or time.monotonic() >= deadline,
                allow_legacy_model_without_invocation_grant=False)
            from mobile_sequence_tool_physical import physical_tool_batch
            physical = None
            try:
                with physical_tool_batch(app.capability_executor, child) as physical:
                    batch = app.capability_executor.execute_ordered([ToolCallItem(tool_call_id="call_" + canonical_json_hash({
                        "operation": key, "invocation": invocation, "provider_call_id": item.call_id})[:32],
                        provider_call_id=item.call_id, provider_item_id=item.provider_item_id,
                        tool_name=item.name, arguments=item.arguments) for item in calls], catalog=projected, context=child)
            except BaseException:
                if physical is not None:
                    physical.wait()
                raise
            finally:
                repository.revoke_invocation(invocation)
            if any(item.status.value in {"uncertain", "timed_out", "cancelled"} for item in batch.results):
                physical.wait(batch.results)
                raise HubRuntimeError(HUB_CAPABILITY_EXECUTION_UNCERTAIN,
                    "A Skill tool effect is unresolved; the model must not replay it.")
            if batch.stopped or any(item.status.value != "succeeded" for item in batch.results):
                raise SequenceOwnerExecutionError("mobile.sequence.skill.tool_failed_or_denied", status="failed",
                    receipt={"tool_execution_ids": [str(item.execution_id) for item in batch.results]})
            messages.append(ChatMessage(role="assistant",
                content=[ContentPart(type="text", text=data["text"])] if data.get("text") else [],
                tool_calls=calls))
            try:
                for call, result in zip(calls, batch.results, strict=True):
                    messages.append(ChatMessage(role="tool", tool_call_id=call.call_id,
                        content=[ContentPart(type="text", text=_json(result.output))]))
                next_context = [item.model_dump(mode="json") for item in messages]
                _json(next_context)
            except ValueError as error:
                # Successful tools are already settled; only the next model turn failed.
                raise SequenceOwnerExecutionError("mobile.sequence.llm.next_context_too_large",
                    receipt={"tool_execution_ids": [str(item.execution_id) for item in batch.results]}) from error
