"""Android model views, separate from lossless source admission and reads.

The private host adapter joins an M01 thought to the exact original adapted
output and executor records. Text heuristics, debug settings and trace windows
cannot authorize a reasoning classification or a memory read.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from types import SimpleNamespace

from core.beichen_hub.contracts import AssistantMessageItem, ModelNextAction, ModelOutput, OutputVisibility, ToolCallItem
from core.beichen_hub.errors import HubRuntimeError
from xingshi_contracts import (
    ExactIntegerCanonicalJson, XingshiAccessDenied, XingshiIntegrityError, canonical_bytes,
)
from mobile_memory_excerpt import excerpt_metadata, presentation_text
from mobile_conversation_routes import MobileConversationRouter
from mobile_governance import MobileGovernance


PRESENTATION_VERSION = "android.memory.presentation.v1"
AUTOMATIC_PRESENTATION_MAX_BYTES = 40_960 - 2
_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,159}\Z")
_THOUGHT_BINDING = ("beichen.llm_gateway", "beichen.model_output_adapter", "provider-reasoning-output-v1")
_TOOL_TYPES = frozenset(direction + "." + category
    for direction in ("action", "inbound", "outbound", "internal")
    for category in ("tool_event", "tool_call", "tool_call_summary", "tool_execution_result", "tool_feedback"))
_SYSTEM_TYPES = frozenset(direction + ".system_notification" for direction in ("inbound", "outbound", "internal"))


@dataclass(frozen=True)
class MemoryPresentation:
    category: str
    body_parts: tuple[dict, ...] = ()
    reasoning_scope: str | None = None
    omission_reason: str | None = None
    tools: tuple[dict, ...] = ()
    proof: dict = field(default_factory=dict)
    # Transient matching hint only. Never change the frozen proof or M01 record.
    live_tool_key: str | None = None


class _EvidenceUnavailable(Exception):
    pass


def _source(zones):
    value = zones.get("source_identity")
    return value.get("source", {}) if isinstance(value, dict) else {}


def _actor(zones):
    value = zones.get("source_identity")
    return value.get("actor", {}) if isinstance(value, dict) else {}


def is_provider_thought(zones):
    proof = _source(zones).get("source_proof")
    return (zones.get("memory_type") == "internal.beichen_thought"
        and _actor(zones).get("kind") == "beichen" and isinstance(proof, dict)
        and tuple(proof.get(key) for key in ("connector_id", "adapter", "protocol")) == _THOUGHT_BINDING)


def response_error_indexes(zones):
    if zones.get("memory_type") != "outbound.beichen_expression" or _actor(zones).get("kind") != "beichen":
        return frozenset()
    return frozenset(index for index, part in enumerate(zones.get("body_parts", ()))
        if part.get("kind") == "structured" and part.get("content_type") == "beichen.response.error")


def _identifier(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def _thought_text(zones):
    parts = zones.get("body_parts", ())
    if len(parts) != 1:
        return None
    part, data = parts[0], parts[0].get("data")
    if part.get("kind") != "structured" or part.get("content_type") != "beichen.model.thought.v1" or not isinstance(data, dict):
        return None
    text = data.get("text")
    return text if isinstance(text, str) and text.strip() else None


def _relation(zones, kind):
    values = [part for part in zones.get("relations", ()) if part.get("kind") == kind]
    return values[0] if len(values) == 1 else None


def safe_business_fields(output):
    """Copy observed bounded fields without deriving business success."""
    if type(output) in (bool, int):
        return {"value": output}
    if not isinstance(output, dict):
        return {}
    candidates = [("", output)]
    if isinstance(output.get("business_result"), dict):
        candidates.append(("business_result.", output["business_result"]))
    wrapped = output.get("output")
    outcome = wrapped.get("outcome") if isinstance(wrapped, dict) else None
    data = outcome.get("data") if isinstance(outcome, dict) else None
    if isinstance(data, dict):
        for name in ("context", "cleanup"):
            if isinstance(data.get(name), dict):
                candidates.append((name + ".", data[name]))
    fields = {}
    for prefix, candidate in candidates:
        for key in ("disposition", "outcome_known", "accepted"):
            value = candidate.get(key)
            if (key == "disposition" and _identifier(value)) or (key != "disposition" and type(value) is bool):
                fields[prefix + key] = candidate[key]
    return fields


def tool_summary(name, tool_call_id, result=None):
    name = _identifier(name) or "unknown_tool"
    payload = result if isinstance(result, dict) else {}
    transport = payload.get("status")
    failed = transport in {"failed", "denied", "timed_out", "cancelled", "skipped"}
    fields = safe_business_fields(payload.get("output"))
    state = "failed" if failed else "recorded" if fields else "unconfirmed"
    if failed:
        detail = "\u6267\u884c\u672a\u6210\u529f"
    elif fields:
        detail = "\u771f\u5b9e\u7ed3\u679c\uff1a" + json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    else:
        detail = "\u672a\u786e\u8ba4\u4e1a\u52a1\u7ed3\u679c"
    if transport in {"succeeded", "failed", "denied", "confirmation_required", "timed_out", "cancelled", "skipped", "uncertain"}:
        detail = "\u6267\u884c\u72b6\u6001\uff1a" + transport + "\uff1b" + detail
    value = {"tool": name, "state": state, "summary": "\u8c03\u7528" + name + "\uff1b" + detail}
    if _identifier(tool_call_id):
        value["tool_call_id"] = tool_call_id
    if transport in {"succeeded", "failed", "denied", "confirmation_required", "timed_out", "cancelled", "skipped", "uncertain"}:
        value["transport_state"] = transport
    if failed and _identifier(payload.get("error_code")):
        value["error_code"] = payload["error_code"]
    if fields:
        value["business_result"] = fields
    return value


def frozen_tool_summaries(zones):
    """Read only the already admitted typed tool source, never user prose."""
    summaries = []
    runtime = _source(zones).get("runtime") or {}
    for part in zones.get("body_parts", ()):
        data = part.get("data") if part.get("kind") == "structured" else None
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("data"), dict) and "event_name" in data:
            data = data["data"]
        name = data.get("llm_name") or data.get("tool_name")
        if _identifier(name):
            result = {"status": data.get("status"), "error_code": data.get("error_code"),
                "output": data.get("output") if "output" in data else data}
            summaries.append(tool_summary(name, data.get("tool_call_id") or runtime.get("tool_call_id"), result))
    return tuple(summaries) or (tool_summary(None, runtime.get("tool_call_id")),)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def live_tool_key(run_id, invocation_id, calls):
    return _digest([run_id, invocation_id, calls])


def classify_reasoning(zones, records, *, run_id, root_event_id):
    """Pure typed classifier; the host must first prove the source DATA scope."""
    text, cause = _thought_text(zones), _relation(zones, "caused_by")
    invocation = _identifier(cause.get("reference_id")) if cause else None
    if not is_provider_thought(zones) or text is None or invocation is None:
        return MemoryPresentation("unknown", reasoning_scope="unknown", omission_reason="scope_unconfirmed")
    selected = [record for record in records if record.run_id == run_id and record.event_id == root_event_id
        and record.invocation_id == invocation]
    outputs = [record for record in selected if record.category.value == "model_output"
        and record.name == "model.output.adapted" and record.source_component == "beichen.agent_runner"]
    if len(outputs) > 1:
        raise XingshiIntegrityError("mobile.memory.presentation.model_output_conflict")
    if not outputs:
        return MemoryPresentation("unknown", reasoning_scope="unknown", omission_reason="scope_unconfirmed")
    try:
        output = ModelOutput.model_validate({key: value for key, value in outputs[0].payload.items() if key != "work_mode_id"})
    except (ValueError, TypeError, AttributeError) as error:
        raise XingshiIntegrityError("mobile.memory.presentation.model_output_invalid") from error
    if output.invocation_id != invocation or not isinstance(output.reasoning, str) or output.reasoning.strip() != text:
        raise XingshiIntegrityError("mobile.memory.presentation.reasoning_output_mismatch")
    calls = [item for item in output.items if isinstance(item, ToolCallItem)]
    executor = [record for record in selected if record.source_component == "beichen.capability_executor"
        and record.category.value in {"tool_call", "tool_result"}]
    joined = {call.tool_call_id: [record for record in executor if record.tool_call_id == call.tool_call_id
        and isinstance(record.payload, dict) and record.payload.get("llm_name") == call.tool_name] for call in calls}
    proof = {"version": PRESENTATION_VERSION, "run_id": run_id, "invocation_id": invocation,
        "model_output_trace_id": str(outputs[0].trace_record_id), "model_output_sha256": _digest(outputs[0].payload)}
    if output.next_action == ModelNextAction.EXECUTE_TOOLS and calls and all(joined.values()):
        summaries = []
        for call in calls:
            results = [record for record in joined[call.tool_call_id] if record.category.value == "tool_result"
                and record.name == "tool.execution." + str(record.payload.get("status"))]
            results.sort(key=lambda record: (record.occurred_at, record.recorded_at, str(record.trace_record_id)))
            summaries.append(tool_summary(call.tool_name, call.tool_call_id, results[-1].payload if results else None))
        proof["executor_trace_ids"] = sorted({str(record.trace_record_id) for values in joined.values() for record in values})
        proof["tool_call_ids"] = [call.tool_call_id for call in calls]
        key = None
        if (all(call.provider_call_id for call in calls) and all(
                item.get("transport_state") == "succeeded" and "business_result" not in item
                for item in summaries)):
            key = live_tool_key(run_id, invocation, [
                (call.provider_call_id, call.tool_name, call.arguments) for call in calls])
        return MemoryPresentation("tool", reasoning_scope="tool_round", omission_reason="verified_tool_round_reasoning",
            tools=tuple(summaries), proof=proof, live_tool_key=key)
    public = [item for item in output.items if isinstance(item, AssistantMessageItem)
        and item.visibility == OutputVisibility.PUBLIC and item.content.strip()]
    if output.next_action == ModelNextAction.FINAL and public and not calls and not executor:
        return MemoryPresentation("primary", tuple(zones["body_parts"]), reasoning_scope="reply", proof=proof)
    return MemoryPresentation("unknown", reasoning_scope="unknown", omission_reason="scope_unconfirmed", proof=proof)


class MobileMemoryPresentationAuthority:
    """Private source-bound reader, not a new tool or trace capability."""
    def __init__(self, host):
        self.host = host

    def _scheduled_root_matches(self, record, scope, connection):
        if not (MobileConversationRouter.is_scheduled_run(record)
                or MobileConversationRouter.is_schedule_review(record)):
            return False
        business = getattr(self.host, "_business_store", None)
        context = business._verification_context(connection, scope) if business is not None else None
        cache, epoch = None, None
        if context is not None:
            # Reuse only this authenticated business transaction. Runtime writes
            # or another connection's commits invalidate the durable ownership.
            database = self.host.app.runtime_state.schedules._database
            runtime_connection = database._connection
            epoch = (runtime_connection, runtime_connection.total_changes,
                database.read_one("PRAGMA data_version")[0])
            cache = context["authorities"].setdefault(("mobile.memory.presentation.scheduled_roots", self, scope), {})
            saved = cache.get(str(record.state.run_id))
            if saved is not None and saved == (record.root_event, epoch):
                return True
        route_host = self.host
        governance = self.host.governance
        if isinstance(governance, MobileGovernance):
            route_host = SimpleNamespace(governance=SimpleNamespace(trusted_host_scope=lambda session_id:
                governance.trusted_host_scope(session_id, connection=connection, scope=scope)))
        router = MobileConversationRouter(SimpleNamespace(formal_host=route_host, app=self.host.app))
        try:
            _, trusted = router._scheduled_target(record)
        except (HubRuntimeError, ValueError) as error:
            raise XingshiAccessDenied("mobile.memory.presentation.source_scope_mismatch") from error
        if (trusted.get("owner_id") != scope.person_id
                or trusted.get("workspace_id") != scope.workspace_id):
            raise XingshiAccessDenied("mobile.memory.presentation.source_scope_mismatch")
        if cache is not None:
            cache[str(record.state.run_id)] = (record.root_event, epoch)
        return True

    def _bound_run(self, zones, scope, connection):
        host, app = self.host, self.host.app
        host.memory._authorize(scope, "formal_memory.read")
        host.memory._binding(connection, scope)
        runtime = _source(zones).get("runtime")
        run_id = _identifier(runtime.get("run_id")) if isinstance(runtime, dict) else None
        if app is None or run_id is None:
            raise _EvidenceUnavailable()
        record = app.runtime_state.run_repository.get(run_id)
        if record is None:
            raise _EvidenceUnavailable()
        if str(record.state.run_id) != run_id:
            raise XingshiIntegrityError("mobile.memory.presentation.run_identity_mismatch")
        root, reply = record.root_event, _relation(zones, "reply")
        if reply is None:
            raise _EvidenceUnavailable()
        internal_root = getattr(root.source, "adapter", None) == "beichen_internal"
        scheduled_root = internal_root and self._scheduled_root_matches(record, scope, connection)
        scope_matches, matches = [], []
        for event in (root, *record.interaction_events):
            trusted = event.source.metadata.get("beichen_trusted_host_scope")
            native_scope = (isinstance(trusted, dict) and trusted.get("owner_id") == scope.person_id
                    and trusted.get("workspace_id") == scope.workspace_id
                    and trusted.get("desktop_session_id") == event.session.session_id
                    and type(trusted.get("desktop_worker_generation")) is int and trusted["desktop_worker_generation"] >= 1)
            if not ((event is root and scheduled_root) or (native_scope and not (event is root and internal_root))):
                continue
            scope_matches.append(event)
            final = app.information_control.final_information_for_event(str(event.event_id))
            if final is not None and str(final.information_id) == reply.get("reference_id") and (
                    str(final.final_hash) != reply.get("reference_revision")
                    or final.path.model_dump(mode="json") != zones.get("path")
                    or str(final.runtime.run_id) != run_id):
                raise XingshiIntegrityError("mobile.memory.presentation.source_binding_mismatch")
            if (final is not None and str(final.information_id) == reply.get("reference_id")
                    and str(final.final_hash) == reply.get("reference_revision")
                    and final.path.model_dump(mode="json") == zones.get("path")
                    and str(final.runtime.run_id) == run_id):
                matches.append(event)
        if root not in scope_matches:
            raise XingshiAccessDenied("mobile.memory.presentation.source_scope_mismatch")
        if not matches:
            raise _EvidenceUnavailable()
        if len(matches) != 1:
            raise XingshiIntegrityError("mobile.memory.presentation.source_conflict")
        return run_id, str(root.event_id)

    def resolve(self, zones, scope, *, cutoff_unix_ms=None, connection=None):
        if connection is not None:
            if connection is not self.host.database._connection or not connection.in_transaction:
                raise XingshiIntegrityError("mobile.memory.presentation.transaction_mismatch")
            depth = getattr(self.host.identity, "_auth_operation_depth", None)
            if depth is not None and depth < 1:
                raise XingshiAccessDenied("mobile.memory.presentation.authenticated_operation_required")
            return self._resolve(zones, scope, cutoff_unix_ms=cutoff_unix_ms, connection=connection)
        with self.host.identity.authenticated_operation():
            self.host.memory._authorize(scope, "formal_memory.read")
            with self.host.database.transaction(write=False) as db:
                return self._resolve(zones, scope, cutoff_unix_ms=cutoff_unix_ms, connection=db)

    def _resolve(self, zones, scope, *, cutoff_unix_ms, connection):
        try:
            run_id, event_id = self._bound_run(zones, scope, connection)
            cause = _relation(zones, "caused_by")
            invocation = _identifier(cause.get("reference_id")) if cause else None
            if invocation is None:
                raise _EvidenceUnavailable()
            repository = getattr(getattr(self.host.app, "xingshi_graph", None), "trace_repository", None)
            if repository is None:
                raise _EvidenceUnavailable()
            rows = repository._database.read_all("""SELECT * FROM trace_records
                WHERE run_id=? AND invocation_id=? AND event_id=?
                AND ((category='model_output' AND name='model.output.adapted' AND source_component='beichen.agent_runner')
                    OR (category IN ('tool_call','tool_result') AND source_component='beichen.capability_executor'))
                ORDER BY row_number""", (run_id, invocation, event_id))
            records = [repository._decode_row(row) for row in rows]
            if cutoff_unix_ms is not None:
                records = [record for record in records if int(record.recorded_at.timestamp() * 1000) <= cutoff_unix_ms
                    and int(record.occurred_at.timestamp() * 1000) <= cutoff_unix_ms]
            result = classify_reasoning(zones, records, run_id=run_id, root_event_id=event_id)
        except _EvidenceUnavailable:
            result = MemoryPresentation("unknown", reasoning_scope="unknown", omission_reason="scope_unconfirmed")
        self.host.memory._authorize(scope, "formal_memory.read")
        return result


def present_memory(zones, *, authority=None, scope=None, cutoff_unix_ms=None, connection=None):
    parts, memory_type, actor = tuple(zones.get("body_parts", ())), zones.get("memory_type"), _actor(zones).get("kind")
    if is_provider_thought(zones):
        if isinstance(authority, MobileMemoryPresentationAuthority) and scope is not None:
            return authority.resolve(zones, scope, cutoff_unix_ms=cutoff_unix_ms, connection=connection)
        return MemoryPresentation("unknown", reasoning_scope="unknown", omission_reason="scope_unconfirmed")
    if memory_type == "internal.beichen_thought":
        return MemoryPresentation("unknown", reasoning_scope="unknown", omission_reason="scope_unconfirmed")
    if memory_type in _TOOL_TYPES or actor == "tool":
        return MemoryPresentation("tool", omission_reason="typed_tool_details", tools=frozen_tool_summaries(zones),
            proof={"version": PRESENTATION_VERSION, "memory_type": memory_type, "actor_kind": actor})
    if memory_type in _SYSTEM_TYPES or actor in {"system", "system_component"}:
        return MemoryPresentation("system", omission_reason="typed_system_activity")
    errors = response_error_indexes(zones)
    body = tuple(part for index, part in enumerate(parts) if index not in errors)
    return MemoryPresentation("primary" if body else "system", body, omission_reason="typed_response_error" if errors else None)


def _bounded_automatic_record(record, decision, *, canonical, max_output_bytes):
    limit = min(AUTOMATIC_PRESENTATION_MAX_BYTES, max_output_bytes - 2)
    if len(canonical_bytes(record, canonical)) <= limit:
        return record
    _, text, text_format = presentation_text({"content": record["body_parts"]})
    actor = _actor(record)
    short_actor = {key: actor[key] for key, cap in (("kind", 64),
        ("channel_account_id", 2048), ("display_name_snapshot", 2048))
        if isinstance(actor.get(key), str) and len(actor[key].encode("utf-8")) <= cap}
    source_position = {"origin_m01_seq": record.get("origin_m01_seq"), "path": record["path"]}
    information_id = _source(record).get("information_id")
    if isinstance(information_id, str) and len(information_id.encode("utf-8")) <= 2048:
        source_position["information_id"] = information_id
    base = {key: record[key] for key in ("record_id", "canonical_memory_id", "modified_at",
        "zone_schema_version", "path", "memory_type", "experienced_at", "origin_m01_seq",
        "renderer_version", "projection_version", "revision", "created_at_unix_ms") if key in record}
    # Do not let a preview claim whole-body live-source deduplication. Original
    # provenance and relations remain available only through the exact get.
    base.update(source_identity={"actor": short_actor, "source": {}, "identity_snapshot": None},
        relations=[], memory_status={"state": "partial", "objective_report": {
            "code": "android.memory.compressed.v1", "full_text_presented": False}})
    budget = 4096
    while True:
        excerpt, metadata, _ = excerpt_metadata(text, budget)
        packet = {**base, "body_parts": [{"kind": "text", "part_id": "android-memory-preview",
            "text": excerpt, "compression": {**metadata, "filtered_text_format": text_format,
                "category": decision.category,
                **({"reasoning_scope": decision.reasoning_scope} if decision.reasoning_scope else {}),
                **({"omission_reason": decision.omission_reason} if decision.omission_reason else {}),
                "lookup": {"dataset": "formal_memory", "record_id": record["record_id"],
                    "modified_at": record["modified_at"]}, "source_position": source_position}}]}
        if len(canonical_bytes(packet, canonical)) <= limit:
            return packet
        if budget == 0:
            raise XingshiIntegrityError("mobile.memory.presentation.locator_exceeds_packet_budget")
        budget //= 2


def automatic_memory_record(record, *, authority=None, scope=None, connection=None,
                            canonical=None, max_output_bytes=1_048_576, live_tool_keys=None,
                            dialogue_run=None):
    """Project before automatic budget selection; exact get stays lossless."""
    decision = present_memory(record, authority=authority, scope=scope, connection=connection)
    if (dialogue_run and decision.reasoning_scope == "reply" and decision.proof
            and decision.proof.get("run_id") not in (None, dialogue_run)):
        # The public reply is a different M01 record. The tool protocol's live
        # reasoning_content belongs to the Runner, not to this automatic view.
        return None
    if live_tool_keys is not None and decision.live_tool_key:
        live_tool_keys[(decision.proof["run_id"], record["canonical_memory_id"], record["modified_at"])] = decision.live_tool_key
    if decision.category == "tool":
        text = "\n".join(item["summary"] for item in decision.tools)
    elif decision.category == "unknown":
        text = "CoT\u81ea\u52a8\u672a\u5c55\u5f00\uff1bscope_unconfirmed"
    elif decision.category == "system":
        text = "\u7cfb\u7edf\u6d3b\u52a8\u5df2\u8bb0\u5f55\uff1b\u8be6\u60c5\u672a\u5c55\u5f00"
    else:
        text = None
    if text is not None:
        locator = str(record["record_id"]) + "@" + str(record["modified_at"])
        bodies = [{"kind": "text", "part_id": "android-memory-activity", "text": text + "\uff1b" + locator}]
    else:
        bodies = list(decision.body_parts)
    relations = [relation for relation in record.get("relations", ()) if relation.get("relation_type") != "runtime_correlation"]
    presented = {**record, "body_parts": bodies, "relations": relations}
    return _bounded_automatic_record(presented, decision,
        canonical=canonical or ExactIntegerCanonicalJson(), max_output_bytes=max_output_bytes)
