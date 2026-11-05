"""Formal task ownership around the standard autonomous Beichen harness.

The original session, source artifacts, tool results and Notebook rows are never
rewritten here. Admission, projection, budgeting and completion use the original
tool contracts, without material checkpoints. Legacy metadata helpers remain
for historical compatibility but are not called by the unified execution path.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import uuid
from datetime import datetime

from core.beichen_hub.contracts import CapabilityPolicyDecision, CapabilityPolicyOutcome
from core.beichen_hub.contracts.prompt import ModelInvocationBinding
from core.llm_core import LLMRoute, ChatMessage, ContentPart
from core.beichen_hub.sidecar_application import _select_chat_route
from core.beichen_hub.agent.messages import _bounded_tool_output, _protocol_groups
from core.beichen_hub.prompting.manager import render_memory_context
from core.beichen_hub.xingshi_graph.formal_analysis import (
    _canonical_json, _sha256_json,
)
from core.beichen_hub.xingshi_graph.notebook_v3 import ThreadLedgerRef
from core.beichen_hub.xingshi_graph import notebook_v3 as original_notebook
from mobile_formal_policy import CURRENT_FORMAL_POLICY_VERSION, require_current_policy, require_terminal_policy
from mobile_formal_projection import MobileFormalTaskCapabilityProvider, model_visible_reading_view
from mobile_formal_diagnostics import emit_formal_diagnostic


CHECKPOINT_PREFIX = "mobile.formal.checkpoint.v1:"
CURSOR_PREFIX = "mobile.formal.cursor.v1:"
FORMAL_CONTEXT_POLICY_VERSION = "mobile.formal.context.v1"
_LEDGER = {"xsy_ledger_write", "xsy_ledger_clear", "xsy_ledger_query"}
_RESEARCH = {"xingshi_query", "xingshi_get_record", "xingshi_get_cognition", "xingshi_audit_cognition"}
_BINDING_FIELDS = (
    "formal_run_id", "formal_job_id", "formal_step_id", "formal_attempt",
    "formal_input_sha256", "formal_source_manifest_sha256", "formal_reading_view_sha256",
)


def is_formal_context(context):
    root = context.root_event
    return (root.source.adapter == "xingshi_formal"
            and root.source.metadata.get("context_policy") == "formal_input_only"
            and root.source.metadata.get("tool_policy") == "formal_long_task")


def formal_context_owner(runner, context):
    if not is_formal_context(context):
        return None
    owner = getattr(runner, "_mobile_formal_context_owner", None)
    if owner is None:
        raise RuntimeError("mobile.formal.context_owner_unavailable")
    return owner


class FormalContextToolPolicy:
    def __init__(self, owner, original):
        self.owner, self.original = owner, original

    def evaluate(self, request, definition, context):
        decision = self.original.evaluate(request, definition, context)
        if decision.outcome != CapabilityPolicyOutcome.ALLOW or not is_formal_context(context):
            return decision
        reason = self.owner.admit_tool(request, definition, context)
        if reason is None:
            return decision
        return CapabilityPolicyDecision(outcome=CapabilityPolicyOutcome.DENY,
            code="mobile.formal.ledger_not_owned" if request.llm_name in _LEDGER
                else "mobile.formal.processing_checkpoint_required", message=reason)


class MobileFormalContextOwner:
    def __init__(self, kernel, root):
        self.kernel, self.root = kernel, Path(root)
        self._lock = threading.RLock()
        self._states = {}
        self._initial_spans = {}
        self._overview_spans = {}
        self._diagnostic_counts = {}
        self.executor = None

    def attach(self):
        app = self.kernel.application
        runner, executor = getattr(app, "agent_runner", None), getattr(app, "capability_executor", None)
        if runner is None or executor is None:
            return
        self.executor = executor
        runner._mobile_formal_context_owner = self
        policy = executor._policy
        if isinstance(policy, FormalContextToolPolicy):
            policy = policy.original
        executor._policy = FormalContextToolPolicy(self, policy)

    @property
    def notebook(self):
        return self.kernel.application.xingshi_graph.notebook_v3_repository

    def _binding(self, context):
        run_id = str(getattr(context, "run_id", None) or context.run_state.run_id)
        record = self.kernel.application.runtime_state.run_repository.get(run_id)
        self.kernel.trusted_execution(run_id, record)
        require_current_policy(self.kernel.business, self.kernel.scope,
            record.root_event.source.metadata["formal_run_id"])
        if record.root_event.source.metadata.get("mobile_formal_context_policy") != FORMAL_CONTEXT_POLICY_VERSION:
            raise RuntimeError("mobile.formal.context_policy_unsupported")
        if context.root_event != record.root_event:
            raise RuntimeError("mobile.formal.context_root_mismatch")
        return {"beichen_run_id": run_id, "context_policy": FORMAL_CONTEXT_POLICY_VERSION,
            "managed_policy_version": CURRENT_FORMAL_POLICY_VERSION,
            **{key: record.root_event.source.metadata[key] for key in _BINDING_FIELDS}}

    def resolve_primary_model(self, context):
        """Bind formal HTTP, prompt grants and tools to the accepted root route."""
        binding = self._binding(context)
        formal_run_id = binding["formal_run_id"]
        record = require_current_policy(self.kernel.business, self.kernel.scope, formal_run_id)
        raw = record.get("model_invocation_binding")
        if not isinstance(raw, dict):
            raise RuntimeError("mobile.formal.model_binding_missing")
        model_binding = ModelInvocationBinding.model_validate(raw)
        if model_binding.model_dump(mode="json") != raw:
            raise RuntimeError("mobile.formal.model_binding_invalid")
        frozen_route = self.kernel.business.get_run(self.kernel.scope, formal_run_id)["route"]
        root_route = context.root_event.execution.model_route
        expected = {key: getattr(model_binding, key) for key in ("channel_id", "model_id")}
        if (root_route is None or any(frozen_route.get(key) != value
                or getattr(root_route, key) != value for key, value in expected.items())
                or context.root_event.source.metadata.get("formal_route_generation") != frozen_route["generation"]):
            raise RuntimeError("mobile.formal.model_route_binding_mismatch")
        app = self.kernel.application
        if app.llm_core_runtime.health_snapshot()["generation"] != frozen_route["generation"]:
            raise RuntimeError("mobile.formal.model_route_generation_changed")
        selected = _select_chat_route(app, expected)
        if any(selected.get(key) != value for key, value in expected.items()):
            raise RuntimeError("mobile.formal.model_route_unavailable")
        with self._lock:
            state = self._state(binding, context.logical_work_thread)
            previous = state.get("model_invocation_binding")
            if previous is not None and previous != raw:
                raise RuntimeError("mobile.formal.model_binding_changed")
            if previous is None:
                state["model_invocation_binding"] = dict(raw)
                self._save(state)
        return LLMRoute(**expected), model_binding

    def validate_model_binding(self, context, model_binding):
        _, expected = self.resolve_primary_model(context)
        if model_binding != expected:
            raise RuntimeError("mobile.formal.model_binding_changed")

    def _path(self, run_id):
        return self.root / (_sha256_json(run_id) + ".json")

    def _save(self, state):
        value = {**state, "state_sha256": _sha256_json(state)}
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(state["binding"]["beichen_run_id"])
        temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(_canonical_json(value))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _state(self, binding, logical=None):
        run_id = binding["beichen_run_id"]
        state = self._states.get(run_id)
        if state is None:
            path = self._path(run_id)
            if path.exists():
                value = json.loads(path.read_text(encoding="utf-8"))
                digest = value.pop("state_sha256")
                if _sha256_json(value) != digest or value.get("schema_version") != 1:
                    raise RuntimeError("mobile.formal.context_metadata_invalid")
                state = value
            else:
                state = {"schema_version": 1, "binding": binding, "thread": None,
                    "pending": {}, "owned": {}, "last_write": None, "clear": None,
                    "active": {}, "retired": {}, "issued": {}, "released": False,
                    "tool_sequence": 0}
            self._states[run_id] = state
        if state["binding"] != binding:
            raise RuntimeError("mobile.formal.context_binding_mismatch")
        if logical is not None:
            thread = {"id": str(logical.thread_id), "generation": int(logical.generation)}
            if state["thread"] not in (None, thread):
                raise RuntimeError("mobile.formal.context_thread_mismatch")
            state["thread"] = thread
        if state["thread"] is None:
            raise RuntimeError("mobile.formal.context_thread_missing")
        return state

    @staticmethod
    def _thread_ref(state):
        return ThreadLedgerRef(logical_work_thread_id=state["thread"]["id"],
            thread_work_generation=state["thread"]["generation"])

    def _tasks(self, state):
        return self.notebook.list_tasks(self._thread_ref(state))

    def _workset(self, state):
        provider = getattr(self.kernel, "provider", None)
        if provider is None:
            provider = MobileFormalTaskCapabilityProvider(lambda: self.kernel.artifacts)
        return provider._reading_workset(self.kernel.artifacts, {"binding": {
            "formal_reading_view_sha256": state["binding"]["formal_reading_view_sha256"]}})

    def _coverage(self, state):
        contract = self._workset(state)["material_contract"]
        required = ["root:scope", *(unit["key"] for page in contract["pages"] for unit in page)]
        self._diagnostic_counts[state["binding"]["beichen_run_id"]] = {
            "required_unit_count": len(required), "material_page_count": len(contract["pages"]),
            "record_group_count": len(contract["record_groups"])}
        digest = _sha256_json({"view_sha256": state["binding"]["formal_reading_view_sha256"],
            "scope": contract["scope"], "required": required})
        coverage = state.setdefault("coverage", {"contract_sha256": digest,
            "presented": {}, "processed": {}, "last_checkpoint": None, "research": None, "finish": None,
            "research_sources": {}, "research_aliases": {}})
        if coverage["contract_sha256"] != digest:
            raise RuntimeError("mobile.formal.processing_scope_changed")
        coverage.setdefault("research_sources", {})
        coverage.setdefault("research_aliases", {})
        return coverage, contract, required

    def _cursor(self, state, *, after_checkpoint=False):
        coverage, contract, _ = self._coverage(state)
        processed = set(coverage["processed"])
        if after_checkpoint:
            processed.update(unit for item in state["active"].values() for unit in item.get("units", []))
        return next((index for index, units in enumerate(contract["pages"])
            if any(unit["key"] not in processed for unit in units)), len(contract["pages"]))

    def _cursor_marker(self, state, *, after_checkpoint=False):
        return CURSOR_PREFIX + state["binding"]["formal_reading_view_sha256"] + ":page:" + str(self._cursor(state,
            after_checkpoint=after_checkpoint))

    @staticmethod
    def _owned_tasks(state, tasks):
        return bool(tasks) and all(task.ledger_task_id in state["owned"]
            and task.revision == state["owned"][task.ledger_task_id]["revision"]
            and task.updated_at == state["owned"][task.ledger_task_id]["updated_at"] for task in tasks)

    def _source_read(self, state, args):
        workset = self._workset(state)
        contract = workset["material_contract"]
        action, page = args.get("action"), args.get("page", 0)
        if type(page) is not int or page < 0:
            return None
        if action == "page":
            if page >= len(workset["batches"]):
                return None
            packet = self.kernel.provider._visible_batch(workset["batches"][page],
                workset["ref_to_alias"], page=page, page_count=len(workset["batches"]))
            return {"mode": "primary", "page": page, "units": [unit["key"] for unit in contract["pages"][page]],
                "groups": sorted({unit["record_group"] for unit in contract["pages"][page]}),
                "expected_output_sha256": _sha256_json(packet)}
        if action != "read":
            return None
        alias = args.get("source_alias")
        pages = workset["alias_pages"].get(alias)
        if pages is None or page >= len(pages):
            return None
        records = pages[page]
        packet = {"source_alias": alias, "page": page, "page_count": len(pages),
            "next_page": page + 1 if page + 1 < len(pages) else None,
            "has_more": page + 1 < len(pages), "records": records}
        units = []
        for record in records:
            digest = _sha256_json({key: value for key, value in record.items() if key != "source_page"})
            units.extend(unit["key"] for parts in contract["pages"] for unit in parts
                if unit["record_sha256"] == digest)
        groups = sorted({unit["record_group"] for parts in contract["pages"] for unit in parts if unit["key"] in units})
        return {"mode": "reread" if units else "research", "page": page, "alias": alias,
            "units": sorted(set(units)), "groups": groups, "next_page": packet["next_page"],
            "expected_output_sha256": _sha256_json(packet)}

    def _outstanding(self, state):
        items = list(state["active"].values())
        items.extend({"units": (item.get("reading") or {}).get("units", []),
            "reading": item.get("reading"), "name": item["name"], "ordinal": item["ordinal"]}
            for item in state["pending"].values() if item.get("retirable"))
        return items

    def _admit_reading(self, state, reading):
        items = self._outstanding(state)
        if not items:
            return None
        coverage, contract, _ = self._coverage(state)
        known = {unit for units in contract["record_groups"].values() for unit in units}
        candidates = [item for item in items if known.intersection(item.get("units", []))]
        seed = min(candidates, key=lambda item: item.get("ordinal", 0)) if candidates else None
        touched = set(seed.get("units", [])) if seed is not None else set()
        incoming = set(reading["units"])
        incomplete_groups = {group for group, units in contract["record_groups"].items()
            if touched.intersection(units) and not set(units) <= set(coverage["presented"])}
        if any(incoming.intersection(contract["record_groups"][group]) - set(coverage["presented"])
                for group in incomplete_groups):
            return None
        if incoming and incoming <= set(coverage["presented"]):
            return None
        return "先处理当前已呈现来源组并用精确检查点保存范围、结果或开放线索，再正常读取新的来源组；同一长记录缺失分片可继续补读。"

    @staticmethod
    def _same_source_presented_this_invocation(state, reading, arguments, invocation_id):
        if reading.get("mode") not in {"primary", "reread"} or not reading.get("units"):
            return False
        selector = {key: arguments[key] for key in ("action", "page", "source_alias") if key in arguments}
        # Only a complete byte-identical result in this invocation's real input
        # can defer a redundant read. Prior visibility alone is insufficient.
        return any(item.get("name") == "xingshi_formal_source"
            and not item.get("research") and item.get("payload_sha256")
            and item.get("presented_invocation_id") == str(invocation_id)
            and item.get("selector") == selector and item.get("reading") == reading
            and item.get("output_sha256") == reading["expected_output_sha256"]
            and set(item.get("units", [])) == set(reading["units"])
            for item in state["active"].values())

    @staticmethod
    def _record_selector(args):
        return {key: args[key] for key in ("dataset", "record_id", "cognition_id", "revision_id", "modified_at") if key in args}

    @staticmethod
    def _query_selectors(value):
        selectors = []
        if isinstance(value, dict):
            if value.get("record_id") and value.get("modified_at"):
                selectors.append({"record_id": value["record_id"], "modified_at": value["modified_at"],
                    **({"dataset": value["read_dataset"]} if value.get("read_dataset") else {})})
            if value.get("cognition_id") and value.get("modified_at"):
                selectors.append({"cognition_id": value["cognition_id"], "modified_at": value["modified_at"]})
            for item in value.values():
                if isinstance(item, (dict, list)):
                    selectors.extend(MobileFormalContextOwner._query_selectors(item))
        elif isinstance(value, list):
            for item in value:
                selectors.extend(MobileFormalContextOwner._query_selectors(item))
        return selectors

    def _admit_research(self, state, name, args, tasks, reading=None):
        coverage, _, _ = self._coverage(state)
        items = self._outstanding(state)
        research = coverage["research"]
        selector = self._record_selector(args)
        if reading is not None:
            selector = {"source_alias": reading["alias"]}
        open_reads = research.get("open_reads", {}) if research else {}
        continuation = open_reads.get(_sha256_json(selector)) if selector else None
        if not items and open_reads:
            if continuation is None:
                return "已开始的必要精读仍缺分块；先沿原 next_offset 或 next_page 补齐，不能改读别的研究对象或提前完成。"
            offset = reading["page"] if reading else args.get("byte_offset", 0)
            if offset != continuation["next"]:
                return "精读续块必须沿原成功回执的精确 next_offset 或 next_page，不能跳过缺口。"
            research["checkpointed"] = False
            return None
        if items:
            if research is None:
                return "研究前先保存当前来源组的检查点、阅读位置与问题，不要一边研究一边正常向后翻页。"
            records = [item for item in items if item.get("research_selector")]
            if records:
                latest = records[-1]
                if (latest["research_selector"] == selector and latest.get("next_offset") is not None
                        and args.get("byte_offset", 0) == latest["next_offset"]):
                    return None
                if (reading is not None and latest["research_selector"] == selector
                        and latest.get("next_page") == reading["page"]):
                    return None
            elif name in {"xingshi_get_record", "xingshi_get_cognition"} and selector and any(
                    all(selector.get(key) == value for key, value in hit.items())
                    for item in items for hit in item.get("query_selectors", [])):
                return None
            return "当前研究返回尚未确认处理；先更新候选或结果并保存精确检查点，再读取不同研究对象。必要的同记录分块精读仍可继续。"
        if not self._owned_tasks(state, tasks) or state["last_write"] is None:
            return "研究前需要本任务真实自身账本，保存问题和正常阅读位置。"
        task = next((task for task in tasks if task.ledger_task_id == state["last_write"]["task_id"]), None)
        if task is None or task.source_path_ref != self._cursor_marker(state) or not task.waiting_or_blockers:
            return "研究前把动态给出的精确游标标记写入 source_path_ref，并将问题写入 waiting_or_blockers；保存成功后再查询或精读。"
        coverage["research"] = {"resume_page": self._cursor(state),
            "write_execution_id": state["last_write"]["execution_id"],
            "questions_sha256": _sha256_json(list(task.waiting_or_blockers)), "checkpointed": False, "open_reads": {}}
        return None

    def _processing_complete(self, state):
        coverage, _, required = self._coverage(state)
        return (set(required) <= set(coverage["processed"]) and not state["active"]
            and not any(item.get("retirable") for item in state["pending"].values())
            and coverage["last_checkpoint"] is not None
            and (coverage["research"] is None or coverage["research"]["checkpointed"]
                and not coverage["research"].get("open_reads")))

    def _remember_research(self, state, pending, result):
        coverage = self._coverage(state)[0]
        output = result.output
        if not isinstance(output, dict):
            return
        if pending["name"] == "xingshi_query":
            for record in output.get("records") or []:
                if (isinstance(record, dict) and record.get("record_id") and record.get("modified_at")
                        and record.get("source_workspace_id")):
                    selector = {"dataset": record.get("read_dataset", output.get("dataset")),
                        "record_id": record["record_id"], "modified_at": record["modified_at"]}
                    key = _sha256_json(selector)
                    provenance = {"source_workspace_id": record["source_workspace_id"],
                        "query_execution_id": str(result.execution_id)}
                    old = coverage["research_sources"].get(key)
                    if old is not None and old["source_workspace_id"] != provenance["source_workspace_id"]:
                        raise RuntimeError("mobile.formal.research_source_owner_changed")
                    coverage["research_sources"][key] = provenance
            return
        selector = pending.get("research_selector")
        branch = coverage["research"]
        if selector is None or branch is None:
            return
        key = _sha256_json(selector)
        reading = pending.get("reading")
        # A paged search index can stop after useful hits; only an opened exact
        # record read owns a mandatory UTF-8 continuation range.
        exact_chunk = isinstance(output.get("chunk_text"), str) and type(output.get("total_bytes")) is int
        if reading is None and not exact_chunk:
            return
        next_part = reading.get("next_page") if reading else output.get("next_offset")
        if next_part is not None:
            branch.setdefault("open_reads", {})[key] = {"selector": selector, "next": next_part}
        else:
            branch.setdefault("open_reads", {}).pop(key, None)
        if pending["name"] != "xingshi_get_record" or next_part is not None:
            return
        provenance = coverage["research_sources"].get(key)
        if provenance is None or selector.get("dataset") not in {"formal_memory", "formal_memory_dialogue"}:
            return
        chunks = {}
        for item in [*state["retired"].values(), *state["active"].values()]:
            if item.get("research_selector") != selector or item.get("pending") is None:
                continue
            receipt = self._result(state, item["pending"])
            part = receipt.output if receipt is not None and receipt.status.value == "succeeded" else None
            if (not isinstance(part, dict) or part.get("record_id") != selector["record_id"]
                    or part.get("modified_at") != selector["modified_at"] or part.get("total_bytes") != output.get("total_bytes")
                    or not isinstance(part.get("chunk_text"), str)
                    or len(part["chunk_text"].encode("utf-8")) != part.get("chunk_bytes")):
                continue
            chunks[part["byte_offset"]] = part
        offset, texts = 0, []
        while offset in chunks:
            part = chunks[offset]
            texts.append(part["chunk_text"])
            offset += part["chunk_bytes"]
            if part.get("next_offset") not in (None, offset):
                return
        if offset != output.get("total_bytes"):
            return
        try:
            record = json.loads("".join(texts))
        except (ValueError, TypeError):
            return
        from mobile_maintained_source import frozen_memory_alias
        source = self.kernel.business.get_source_binding(self.kernel.scope, state["binding"]["formal_run_id"])
        alias = frozen_memory_alias(source["receipt"]["bundle"], self._workset(state)["reading_view"], record,
            source_workspace_id=provenance["source_workspace_id"])
        if alias is not None:
            coverage["research_aliases"][key] = {**selector, "source_alias": alias,
                "source_workspace_id": provenance["source_workspace_id"], "record_sha256": _sha256_json(record),
                "get_execution_id": str(result.execution_id)}

    def _finish_confirmed(self, state):
        finish = self._coverage(state)[0]["finish"]
        if finish is None:
            return False
        result = self._result(state, finish["pending"])
        durable = self.kernel.artifacts.load_formal_task_state(state["binding"]["beichen_run_id"])
        return (result is not None and result.status.value == "succeeded" and isinstance(durable, dict)
            and _sha256_json(durable.get("finish")) == finish["finish_sha256"])

    def _ledger_empty(self, state):
        try:
            return not self._tasks(state)
        except KeyError as error:
            if error.args != ("notebook.thread_ledger_container_not_found",):
                raise
        # Original FINAL delivery can retire the empty logical-thread container.
        # Missing is not empty: require its exact original destruction receipt.
        ref = self._thread_ref(state)
        parameters = (ref.logical_work_thread_id, ref.thread_work_generation)
        with self.notebook.database.transaction() as connection:
            row = connection.execute("SELECT * FROM thread_ledger_tombstones WHERE logical_work_thread_id=? AND thread_work_generation=?", parameters).fetchone()
            remaining = connection.execute("SELECT 1 FROM thread_ledger_containers WHERE logical_work_thread_id=? AND thread_work_generation=? UNION ALL SELECT 1 FROM thread_ledger_tasks WHERE logical_work_thread_id=? AND thread_work_generation=? LIMIT 1", parameters + parameters).fetchone()
        if row is None or remaining is not None:
            return False
        if any(not row[key] or row[key] == "legacy-unverified" for key in (
                "destroy_outbox_id", "fencing_token", "terminal_kind", "terminal_proof_id", "terminal_proof_receipt_id")):
            return False
        payload = {"destroy_outbox_id": row["destroy_outbox_id"],
            "logical_work_thread_id": ref.logical_work_thread_id,
            "thread_work_generation": ref.thread_work_generation, "ledger_empty": True,
            **{key: row[key] for key in ("terminal_kind", "terminal_proof_id",
                "terminal_proof_receipt_id", "container_revision", "destroyed_at")}}
        return (type(row["container_revision"]) is int and row["container_revision"] > 0
            and original_notebook._sha256_json(payload) == row["receipt_sha256"])

    def _result(self, state, pending):
        result = self.executor.lookup_existing(state["binding"]["beichen_run_id"], pending["tool_call_id"])
        if result is None:
            return None
        repository = self.executor._repository
        row = repository._database.read_one("SELECT * FROM tool_executions WHERE execution_id=?",
            (str(result.execution_id),))
        if row is None:
            raise RuntimeError("mobile.formal.context_tool_receipt_missing")
        request = repository._decode_request(row)
        caller = repository._decode_binding(row)
        if (str(request.execution_id) != pending["execution_id"]
                or str(result.run_id) != state["binding"]["beichen_run_id"]
                or str(result.invocation_id) != pending["invocation_id"]
                or request.arguments_hash != pending["arguments_hash"]
                or result.llm_name != pending["name"]
                or request.provider_call_id != pending["provider_call_id"]
                or caller is None or not caller.thread_bound
                or caller.logical_thread_id != state["thread"]["id"]
                or caller.logical_thread_generation != state["thread"]["generation"]):
            raise RuntimeError("mobile.formal.context_tool_receipt_mismatch")
        return result

    def _accept_write(self, state, pending, result):
        receipt = result.output.get("task") if isinstance(result.output, dict) else None
        if not isinstance(receipt, dict):
            return
        task_id = receipt.get("ledger_task_id")
        try:
            task = self.notebook.get_task(self._thread_ref(state), task_id)
        except KeyError:
            return
        # The original Notebook write validates fields under its serialized
        # working-set lock and SQL revision CAS. Its receipt exposes id/time;
        # do not impose a second version protocol absent from that contract.
        if (task.updated_at != receipt.get("updated_at")
                or (pending["before_ids"] and task_id not in state["owned"])):
            return
        if (not pending["before_ids"] and task_id not in state["owned"]
                and (task.created_at != task.updated_at
                    or not result.started_at <= datetime.fromisoformat(task.created_at) <= result.finished_at)):
            return
        proof = {"task_id": task_id, "updated_at": task.updated_at,
            "revision": task.revision, "execution_id": str(result.execution_id),
            "tool_call_id": str(result.tool_call_id), "pending": pending}
        state["owned"][task_id] = proof
        state["last_write"], state["clear"] = proof, None

    def _collect(self, state, *, terminal=False):
        # The original executor has already checked grants, arguments, typed
        # business fields and cancellation. Preserve old process metadata;
        # only correlate actual run/thread effects, never compare source bodies.
        for key, pending in list(state["pending"].items()):
            result = self._result(state, pending)
            if result is None:
                continue
            emit_formal_diagnostic("tool.result", run_id=state["binding"]["beichen_run_id"],
                invocation_id=str(result.invocation_id), formal_run_id=state["binding"]["formal_run_id"],
                job_id=state["binding"]["formal_job_id"], step_id=state["binding"]["formal_step_id"],
                tool_name=pending["name"], outcome=result.status.value, failure_code=result.error_code,
                duration_ms=max(0, int((result.finished_at - result.started_at).total_seconds() * 1000)))
            del state["pending"][key]
            if result.status.value != "succeeded":
                continue
            if pending["name"] == "xsy_ledger_write":
                self._accept_write(state, pending, result)
            elif pending["name"] == "xsy_ledger_clear":
                output = result.output
                if (isinstance(output, dict) and output.get("cleared") is True
                        and type(output.get("cleared_count")) is int
                        and output["cleared_count"] == len(pending["before_ids"])
                        and self._ledger_empty(state)):
                    state["clear"] = {"execution_id": str(result.execution_id),
                        "tool_call_id": str(result.tool_call_id), "pending": pending,
                        "task_ids": pending["before_ids"]}
            elif pending["name"] == "xingshi_formal_finish":
                output = result.output
                if isinstance(output, dict) and output.get("finished") is True:
                    state["finish_receipt"] = {"execution_id": str(result.execution_id),
                        "decision": output.get("decision"), "pending": pending}

    def admit_tool(self, request, definition, context):
        # Called only after the original executor's schema, guard and policy.
        binding = self._binding(context)
        with self._lock:
            state = self._state(binding, context.logical_work_thread)
            self._collect(state)
            name, args = request.llm_name, request.arguments
            tasks = self._tasks(state) if name in _LEDGER else ()
            current_ids = [task.ledger_task_id for task in tasks]
            if name in _LEDGER:
                if tasks and not self._owned_tasks(state, tasks):
                    self._save(state)
                    return "This formal thread contains another task's ledger; do not read, overwrite or clear it. A separate logical thread is required."
                if name in {"xsy_ledger_write", "xsy_ledger_query"} and args.get("ledger_task_id") not in (None, *current_ids):
                    return "The requested ledger is not owned by this formal run."
            state["tool_sequence"] += 1
            state["pending"][str(request.tool_call_id)] = {
                "execution_id": str(request.execution_id), "ordinal": state["tool_sequence"],
                "tool_call_id": str(request.tool_call_id), "provider_call_id": request.provider_call_id,
                "invocation_id": str(request.invocation_id), "arguments_hash": request.arguments_hash,
                "name": name, "before_ids": current_ids}
            self._save(state)
        return None

    def observe(self, context):
        binding = self._binding(context)
        with self._lock:
            state = self._state(binding, context.logical_work_thread)
            self._collect(state)
            self._save(state)

    def _initial(self, state):
        run_id = state["binding"]["beichen_run_id"]
        if run_id not in self._initial_spans:
            view = self.kernel.artifacts.load_reading_view(state["binding"]["formal_reading_view_sha256"])
            initial = list(model_visible_reading_view(view).get("selected_evidence_batches") or [])[:1]
            span = "\u521d\u59cb\u6765\u6e90\u9875\uff1a" + _canonical_json(initial) + "\n"
            self._initial_spans[run_id] = (span, bool(initial), _sha256_json(initial))
            repository = getattr(getattr(self.kernel, "application", None), "runtime_state", None)
            if repository is not None:
                record = repository.run_repository.get(run_id)
                lines = (part.text or "" for part in record.root_event.payload.content if part.kind == "text")
                self._overview_spans[run_id] = next((line + "\n" for text in lines for line in text.splitlines()
                    if line.startswith("来源概览：")), None)
        span, present, digest = self._initial_spans[run_id]
        coverage, contract, _ = self._coverage(state)
        if "root:scope" not in state["active"] and "root:scope" not in state["retired"]:
            state["active"]["root:scope"] = {"name": "initial_material_scope",
                "output_sha256": coverage["contract_sha256"], "units": ["root:scope"]}
        if present and "root:0" not in state["active"] and "root:0" not in state["retired"]:
            state["active"]["root:0"] = {"name": "initial_source_page", "output_sha256": digest,
                "ordinal": 0, "units": [unit["key"] for unit in contract["pages"][0]]}
        return span

    def confirm_presentation(self, context, request, invocation_id):
        """Only a completed real invocation can confirm its exact sealed input."""
        with self._lock:
            state = self._state(self._binding(context), context.logical_work_thread)
            coverage, _, _ = self._coverage(state)
            messages = request.input.messages
            texts = [part.text or "" for message in messages for part in message.content if part.type == "text"]
            tools = {(message.tool_call_id, _sha256_json(json.loads(message.content[0].text)))
                for message in messages if message.role == "tool" and len(message.content) == 1
                and message.content[0].type == "text"}
            span = self._initial_spans[state["binding"]["beichen_run_id"]][0]
            for key, item in state["active"].items():
                present = ((key == "root:0" and any(span in text for text in texts))
                    or (key == "root:scope" and any("来源概览：" in text and "任务范围：" in text for text in texts))
                    or item.get("payload_sha256") and (item["provider_call_id"], item["payload_sha256"]) in tools)
                if not present:
                    continue
                item["presented_invocation_id"] = str(invocation_id)
                for unit in item.get("units", []):
                    coverage["presented"][unit] = str(invocation_id)
            for marker, issued in state["issued"].items():
                if not issued["consumed"] and any(marker in text for text in texts) and all(
                        key in state["active"] and state["active"][key].get("presented_invocation_id") for key in issued["keys"]):
                    issued["presented"] = True
            self._save(state)

    def project(self, context, frozen, manager):
        """Expose current time and the exact run's current ledger, not other memory."""
        with self._lock:
            state = self._state(self._binding(context), context.logical_work_thread)
            self._collect(state)
            tasks = self._tasks(state)
            own = self._owned_tasks(state, tasks)
            selected = []
            for item in frozen.context.selected:
                fragment = item.fragment
                if fragment.provider_id != "xingshi.notebook.v3":
                    continue
                metadata = fragment.metadata
                if fragment.category == "current_time" or (own
                        and metadata.get("notebook_segment_kind") == "thread_ledger"
                        and metadata.get("logical_work_thread_id") == state["thread"]["id"]
                        and metadata.get("thread_work_generation") == state["thread"]["generation"]):
                    selected.append(item)
            retrieval = frozen.context.model_copy(update={"selected": selected,
                "total_characters": sum(len(item.fragment.content) for item in selected),
                "omitted_count": frozen.context.omitted_count + len(frozen.context.selected) - len(selected)})
            self._save(state)
            return manager._replace_memory_context(frozen, retrieval, render_memory_context(retrieval))

    def bind_budgeted_history(self, context, frozen, budget, manager):
        """Use the harness compactor; no ledger receipt authorizes context trimming."""
        if not budget.compaction.removed_messages:
            return frozen
        marker, *suffix = budget.compaction.messages
        retained_prior = max(0, len(frozen.prior_messages) - budget.compaction.removed_messages)
        prior = [marker, *suffix[:retained_prior]] if retained_prior else []
        continuation = suffix[retained_prior:] if retained_prior else [marker, *suffix]
        return manager.bind_compacted_history(frozen, prior, continuation)

    def diagnostic_snapshot(self, beichen_run_id):
        # Memory only; no proof, source loading or state persistence.
        with self._lock:
            state = self._states.get(beichen_run_id)
            if state is None:
                return {}
            written = state.get("last_write")
            stamp = None
            if written is not None:
                try:
                    stamp = int(datetime.fromisoformat(written["updated_at"]).timestamp() * 1000)
                except (KeyError, ValueError, TypeError):
                    pass
            return {"pending_group_count": len(state.get("pending", {})),
                "ledger_cleared": state.get("clear") is not None,
                "last_ledger_write_unix_ms": stamp}

    def _completion_receipt(self, state):
        finish = state.get("finish_receipt") or state.get("coverage", {}).get("finish")
        candidates = [finish["pending"]] if finish else []
        candidates.extend(item for item in state["pending"].values()
            if item["name"] == "xingshi_formal_finish")
        for pending in candidates:
            result = self._result(state, pending)
            output = result.output if result is not None else None
            if (result is None or result.status.value != "succeeded"
                    or not isinstance(output, dict) or output.get("finished") is not True):
                continue
            # The original finish handler owns typed business acceptance.
            # Match its actual durable task outcome, not its body character/hash.
            durable = self.kernel.artifacts.load_formal_task_state(state["binding"]["beichen_run_id"])
            actual = durable.get("finish") if isinstance(durable, dict) else None
            if isinstance(actual, dict) and actual.get("decision") == output.get("decision"):
                return {"execution_id": str(result.execution_id), "decision": output.get("decision")}
        return None

    def evidence(self, beichen_run_id):
        record = self.kernel.application.runtime_state.run_repository.get(beichen_run_id)
        execution = self.kernel.trusted_execution(beichen_run_id, record)
        managed = require_terminal_policy(self.kernel.business, self.kernel.scope, execution["formal_run_id"])
        if (managed is None
                or record.root_event.source.metadata.get("mobile_formal_context_policy") != FORMAL_CONTEXT_POLICY_VERSION):
            raise RuntimeError("mobile.formal.context_policy_unsupported")
        binding = {"beichen_run_id": str(beichen_run_id), "context_policy": FORMAL_CONTEXT_POLICY_VERSION,
            "managed_policy_version": managed["managed_policy_version"],
            **{key: record.root_event.source.metadata[key] for key in _BINDING_FIELDS}}
        with self._lock:
            state = self._state(binding)
            finish = self._completion_receipt(state)
            write, clear = state["last_write"], state["clear"]
            value = {"schema_version": 1, "managed_policy_version": managed["managed_policy_version"],
                "context_policy": FORMAL_CONTEXT_POLICY_VERSION, "beichen_run_id": str(beichen_run_id),
                "formal_run_id": binding["formal_run_id"], "job_id": binding["formal_job_id"],
                "step_id": binding["formal_step_id"], "attempt": binding["formal_attempt"],
                "input_sha256": binding["formal_input_sha256"],
                "source_manifest_sha256": binding["formal_source_manifest_sha256"],
                "logical_work_thread_id": state["thread"]["id"],
                "thread_work_generation": state["thread"]["generation"],
                "ledger_task_ids": list(clear["task_ids"]) if clear else list(state["owned"]),
                "write_execution_id": write["execution_id"] if write else None,
                "clear_execution_id": clear["execution_id"] if clear else None,
                "cleared": bool(clear and self._ledger_empty(state)),
                "finish_execution_id": finish["execution_id"] if finish else None,
                "finish_decision": finish["decision"] if finish else None,
                "terminal_state": record.state.status.value}
            # Reading current or historical evidence never rewrites metadata.
            return {**value, "evidence_sha256": _sha256_json(value)}

    def release(self, beichen_run_id):
        # Retain the original terminal/unknown-effects/thread fence; a ledger
        # write/clear/coverage receipt does not authorize process cleanup.
        self.terminal_evidence(beichen_run_id)
        with self._lock:
            state = self._states[str(beichen_run_id)]
            state["released"] = True
            self._save(state)
        return {"state": "released", "beichen_run_id": str(beichen_run_id)}

    def terminal_evidence(self, beichen_run_id):
        """Read exact stopped-attempt ownership without claiming ledger clear."""
        record = self.kernel.application.runtime_state.run_repository.get(beichen_run_id)
        execution = self.kernel.trusted_execution(beichen_run_id, record)
        managed = require_terminal_policy(self.kernel.business, self.kernel.scope, execution["formal_run_id"])
        if managed is None:
            raise RuntimeError("mobile.formal.context_terminal_policy_unconfirmed")
        if (record.state.status.value not in {"completed", "failed", "timed_out", "cancelled"}
                or record.state.failure_code == "HUB-AGENT-MODEL-INVOCATION-UNCERTAIN"
                or record.root_event.source.metadata.get("mobile_formal_context_policy") != FORMAL_CONTEXT_POLICY_VERSION):
            raise RuntimeError("mobile.formal.context_terminal_unconfirmed")
        repository = getattr(self.executor, "_repository", None)
        blockers = getattr(repository, "release_blockers_for_runs", None)
        if not callable(blockers):
            raise RuntimeError("mobile.formal.context_terminal_tool_evidence_unavailable")
        if blockers((str(beichen_run_id),)):
            raise RuntimeError("mobile.formal.context_terminal_effects_unknown")
        threads = self.kernel.application.runtime_state.logical_work_thread_repository
        thread = threads.get_for_run(beichen_run_id).ref
        foreign = threads._database.read_one("""SELECT 1 FROM logical_work_thread_runs
            WHERE thread_id=? AND thread_generation=? AND run_id<>? LIMIT 1""",
            (str(thread.thread_id), int(thread.generation), str(beichen_run_id)))
        if foreign is not None:
            raise RuntimeError("mobile.formal.context_terminal_thread_not_owned")
        binding = {"beichen_run_id": str(beichen_run_id), "context_policy": FORMAL_CONTEXT_POLICY_VERSION,
            "managed_policy_version": managed["managed_policy_version"],
            **{key: record.root_event.source.metadata[key] for key in _BINDING_FIELDS}}
        with self._lock:
            state = self._state(binding, thread)
            self._collect(state, terminal=True)
            try:
                tasks = self._tasks(state)
            except KeyError as error:
                if error.args != ("notebook.thread_ledger_container_not_found",) or not self._ledger_empty(state):
                    raise RuntimeError("mobile.formal.context_terminal_ledger_unconfirmed") from error
                tasks = ()
            for task in tasks:
                proof = state["owned"].get(task.ledger_task_id)
                if (proof is None or proof["updated_at"] != task.updated_at or proof["revision"] != task.revision
                        or self._result(state, proof["pending"]) is None):
                    raise RuntimeError("mobile.formal.context_terminal_ledger_not_owned")
            value = {"schema_version": 1, "beichen_run_id": str(beichen_run_id),
                "managed_policy_version": managed["managed_policy_version"],
                **{key: execution[key] for key in ("formal_run_id", "job_id", "step_id", "attempt",
                    "input_sha256", "source_manifest_sha256")},
                "logical_work_thread_id": state["thread"]["id"],
                "thread_work_generation": state["thread"]["generation"],
                "ledger_task_ids": sorted(task.ledger_task_id for task in tasks),
                "retained_ledger_sha256": _sha256_json([task.to_dict() for task in tasks]),
                "ledger_cleared": False, "cleanup_mode": "process_metadata_only"}
            return {**value, "evidence_sha256": _sha256_json(value)}

    def release_terminal(self, beichen_run_id, receipt):
        """Retire only process projections; preserve Notebook and original audit."""
        evidence = self.terminal_evidence(beichen_run_id)
        from mobile_formal_terminal_exit import verify_terminal_release
        verified = verify_terminal_release(self.kernel, beichen_run_id, receipt)
        expected = {key: value for key, value in receipt.items() if key != "receipt_sha256"}
        if (verified != {"state": "verified", "receipt_id": receipt.get("receipt_id")}
                or receipt.get("receipt_sha256") != _sha256_json(expected)
                or receipt.get("state") != "boundary_recorded"
                or receipt.get("phase") not in {"failed", "cancelled", "abandoned"}
                or receipt.get("process_evidence") != evidence
                or not receipt.get("information_id") or not receipt.get("m01_sequence")
                or not receipt.get("canonical_memory_id")):
            raise RuntimeError("mobile.formal.context_terminal_receipt_invalid")
        with self._lock:
            state = self._states[str(beichen_run_id)]
            previous = state.get("terminal_release")
            identity = {key: receipt[key] for key in ("receipt_id", "receipt_sha256", "phase")}
            if previous is not None and previous != identity:
                raise RuntimeError("mobile.formal.context_terminal_release_conflict")
            state["terminal_release"], state["released"] = identity, True
            self._save(state)
            self._initial_spans.pop(str(beichen_run_id), None)
        return {"state": "released", "beichen_run_id": str(beichen_run_id),
            "receipt_id": receipt["receipt_id"], "ledger_cleared": False,
            "cleanup_mode": "process_metadata_only"}
