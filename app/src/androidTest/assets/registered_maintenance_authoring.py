"""Current registered, model-authored acceptance objectives and passive receipts.

Only the ordinary composer/AgentRunner and its real tools create or execute
work. This test namespace supplies objectives, not authored candidate bytes,
confirmation grants, channel configuration, or an alternate executor.
"""
from contextlib import closing
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import uuid
import zipfile
import zlib


_base = None
_case = {}
_ui = None
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
MAX_JOURNAL_BYTES = 16 * 1024 * 1024
MAX_ROWS = 192
_PREFIXES = ("request", "result", "caller_binding", "invocation_grant", "effect_receipt", "delivery_receipt")
PROFILES = frozenset({"author_tool", "author_ability", "standalone_skill", "standalone_mcp", "full_materials", "phone_alarm"})
MCP_FIXTURE_INPUT_SCHEMA = {
    "properties": {"value": {"title": "Value", "type": "integer"}},
    "required": ["value"], "title": "maintenance_doubleArguments", "type": "object",
}


def initialize(original_probe, ui_reader):
    global _base, _ui
    namespace = getattr(original_probe, "__globals__", None)
    if not isinstance(namespace, dict) or not all(key in namespace for key in ("_scope", "_begin_live", "_state", "check", "sha")):
        raise RuntimeError("registered.maintenance.current_facade_required")
    _base, _ui = namespace, ui_reader


def check(value, code):
    _base["check"](value, code)


def sha(value):
    return _base["sha"](value)


def _owner(bridge):
    return _base["_scope"](bridge)


def _bounded_decode(row, prefix, *, required=False):
    payload = row[prefix + "_payload"]
    if payload is None:
        check(not required and row[prefix + "_sha256"] is None, "original_journal_payload_missing")
        return None
    count, digest, codec = row[prefix + "_bytes"], row[prefix + "_sha256"], row[prefix + "_codec"]
    check(type(count) is int and 0 <= count <= MAX_PAYLOAD_BYTES and isinstance(payload, bytes)
        and len(payload) <= MAX_PAYLOAD_BYTES and isinstance(digest, str), "original_journal_payload_budget_invalid")
    if codec == "json":
        raw = payload
    else:
        check(codec == "json+zlib", "original_journal_codec_invalid")
        decoder = zlib.decompressobj()
        raw = decoder.decompress(payload, MAX_PAYLOAD_BYTES + 1)
        check(len(raw) <= MAX_PAYLOAD_BYTES and decoder.eof and not decoder.unconsumed_tail and not decoder.unused_data,
            "original_journal_compression_invalid")
    check(len(raw) == count and hashlib.sha256(raw).hexdigest() == digest, "original_journal_payload_hash_changed")
    value = json.loads(raw)
    check(isinstance(value, dict), "original_journal_payload_invalid")
    return value


def _journal(owner, run_id):
    from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri
    from core.beichen_hub.contracts import ToolExecutionRequest, ToolExecutionResult, CapabilityInvocationGrant, canonical_json_hash
    from core.beichen_hub.capabilities.execution_evidence import ToolExecutionCallerBinding, ToolEffectReceipt, ToolResultDeliveryReceipt

    record = owner.formal_host.trusted_run(run_id, read_only=True)
    check(record.root_event.session.session_id in _base["_state"]["sessions"], "author_run_not_test_owned")
    repository = owner.app.runtime_state.tool_executions
    columns = ["execution_id", "status", "effect_stage", "origin_kind", "late_result_payload IS NOT NULL AS late_result_present"]
    sizes = []
    for prefix in _PREFIXES:
        sizes.extend(["length(" + prefix + "_payload) AS " + prefix + "_stored_bytes", prefix + "_bytes"])
        columns.extend([prefix + "_codec", prefix + "_sha256", prefix + "_bytes",
            "CASE WHEN typeof(" + prefix + "_payload)='blob' AND length(" + prefix + "_payload)<=? "
            "AND " + prefix + "_bytes BETWEEN 0 AND ? THEN " + prefix + "_payload END AS " + prefix + "_payload"])
    # One readonly SQLite snapshot covers size checks and exact BLOB fetching.
    with closing(sqlite3.connect(sqlite_file_uri(repository._database.path) + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        budgets = db.execute("SELECT " + ",".join(sizes) + " FROM tool_executions WHERE run_id=? ORDER BY rowid LIMIT ?",
            (run_id, MAX_ROWS + 1)).fetchall()
        check(0 < len(budgets) <= MAX_ROWS, "original_journal_record_budget_invalid")
        total = 0
        for row in budgets:
            for prefix in _PREFIXES:
                stored, decoded = row[prefix + "_stored_bytes"], row[prefix + "_bytes"]
                if stored is not None:
                    check(type(stored) is int and type(decoded) is int and 0 <= stored <= MAX_PAYLOAD_BYTES
                        and 0 <= decoded <= MAX_PAYLOAD_BYTES, "original_journal_payload_budget_invalid")
                    total += stored + decoded
        check(total <= MAX_JOURNAL_BYTES, "original_journal_total_budget_exceeded")
        rows = db.execute("SELECT " + ",".join(columns) + " FROM tool_executions WHERE run_id=? ORDER BY rowid LIMIT ?",
            (*(value for _ in _PREFIXES for value in (MAX_PAYLOAD_BYTES, MAX_PAYLOAD_BYTES)), run_id, MAX_ROWS + 1)).fetchall()
    items = []
    for row in rows:
        request = ToolExecutionRequest.model_validate(_bounded_decode(row, "request", required=True))
        result = ToolExecutionResult.model_validate(_bounded_decode(row, "result", required=True))
        caller = ToolExecutionCallerBinding.model_validate(_bounded_decode(row, "caller_binding", required=True))
        grant_raw, effect_raw, delivery_raw = (_bounded_decode(row, prefix) for prefix in _PREFIXES[3:])
        grant = CapabilityInvocationGrant.model_validate(grant_raw) if grant_raw is not None else None
        effect = ToolEffectReceipt.model_validate(effect_raw) if effect_raw is not None else None
        delivery = ToolResultDeliveryReceipt.model_validate(delivery_raw) if delivery_raw is not None else None
        check(row["status"] == "completed" and (row["effect_stage"] == "result_recorded"
                or row["effect_stage"] == "uncertain" and result.status.value == "failed") and not row["late_result_present"]
            and request.execution_id == result.execution_id == row["execution_id"]
            and request.run_id == result.run_id == caller.run_id == run_id
            and request.invocation_id == result.invocation_id == caller.invocation_id
            and all(getattr(request, key) == getattr(result, key) for key in
                ("tool_call_id", "capability_id", "llm_name", "catalog_generation", "catalog_hash"))
            and request.arguments_hash == canonical_json_hash(request.arguments)
            and caller.source_adapter == record.root_event.source.adapter
            and caller.source_instance_id == record.root_event.source.instance_id,
            "original_tool_binding_or_settlement_changed")
        if caller.origin_kind.value == "model":
            snapshot = owner.app.xingshi_graph.prompt_snapshots.get_for_invocation(request.invocation_id)
            check(snapshot is not None and snapshot.run_id == run_id and snapshot.root_event_id == record.root_event.event_id
                and snapshot.capability_catalog.generation == request.catalog_generation
                and snapshot.capability_catalog.catalog_hash == request.catalog_hash, "original_frozen_catalog_changed")
            definitions = [item for item in snapshot.capability_catalog.capabilities
                if item.capability_id == request.capability_id and item.llm_name == request.llm_name]
            if result.status.value == "succeeded":
                check(len(definitions) == 1, "original_tool_definition_missing")
                definition = definitions[0]
                if not definition.foundational:
                    model = snapshot.model_binding
                    check(grant is not None and grant.used_count > 0 and grant.definition_hash == definition.definition_hash
                        and all(getattr(grant, key) == getattr(request, key) for key in
                            ("run_id", "invocation_id", "capability_id", "llm_name", "catalog_generation", "catalog_hash"))
                        and model is not None and grant.provider_id == model.channel_id and grant.model_id == model.model_id
                        and grant.configuration_revision == (model.configuration_revision or 0)
                        and grant.model_generation == request.runtime_generation, "original_exact_d2_d3_consumption_missing")
        else:
            check(caller.origin_kind.value == "ability_protocol" and caller.parent_operation_id
                and caller.protocol_invocation_id and caller.protocol_node_id, "unrequested_tool_origin")
        effect_proof = _effect_proof(owner, request, result, effect)
        if delivery is not None:
            check(delivery.execution_id == request.execution_id and delivery.source_run_id == run_id
                and delivery.source_invocation_id == request.invocation_id, "original_result_delivery_changed")
        items.append({"request": request, "result": result, "caller": caller, "grant": grant, "effect_stage": row["effect_stage"],
            "effect": effect, "delivery": delivery, "effect_proof": effect_proof})
    return items


def _effect_proof(owner, request, result, effect):
    from core.beichen_hub.contracts import canonical_json_hash, sequence_canonical_hash
    if effect is None or effect.result_hash is None:
        return None
    if effect.owner_id != "beichen.sequence_protocol":
        check(effect.result_hash == canonical_json_hash(result.output), "original_effect_result_hash_changed")
        return {"result_hash_scope": "public_output", "result_hash_recomputed": True}
    # The original owner hashes its full result, not the model projection.
    prefix = "sequence_journal.invocation:"
    check(request.capability_id in {"beichen.protocol_registry.invoke", "beichen.sequence.run_protocol"}
        and isinstance(effect.result_ref, str) and effect.result_ref.startswith(prefix), "original_sequence_effect_reference_changed")
    invocation = effect.result_ref[len(prefix):]
    row = owner.app.sequence_runtime.invocation_journal.read(invocation)
    check(row is not None and row["invocation_id"] == invocation == result.output.get("invocation_id") and row["status"] == "completed"
        and result.output.get("status") == "completed"
        and row["protocol_id"] == request.arguments["protocol_id"] == result.output.get("protocol_id")
        and row["parent_operation_id"] == str(request.execution_id)
        and row["input_hash"] == sequence_canonical_hash(request.arguments.get("input") or {})
        and effect.receipt_id == "sequence_protocol:" + invocation
        and effect.effect_identity == "protocol:" + row["protocol_id"] + ":invocation:" + invocation,
        "original_sequence_effect_invocation_binding_changed")
    check(len(row["caller_binding_json"].encode("utf-8")) <= 256 * 1024, "original_sequence_caller_budget_exceeded")
    caller = json.loads(row["caller_binding_json"])
    root = owner.formal_host.trusted_run(request.run_id, read_only=True).root_event
    frozen = caller.get("android_sequence_frozen_graph_v1", {})
    pin = (row["protocol_id"], row["protocol_version"], frozen.get("definition_hash"))
    definition = owner.app.sequence_activation_owner.store.protocols.get(pin)
    check(caller.get("kind") == "capability_execution" and caller.get("event_id") == root.event_id
        and caller.get("run_id") == request.run_id and caller.get("invocation_id") == request.invocation_id
        and caller.get("runtime_generation") == request.runtime_generation
        and isinstance(row["protocol_version"], str) and row["protocol_version"]
        and re.fullmatch(r"[a-f0-9]{64}", row["output_hash"] or "") is not None
        and definition is not None and sequence_canonical_hash(definition.model_dump(mode="json")) == pin[2],
        "original_sequence_effect_caller_changed")
    check(effect.result_hash != canonical_json_hash(result.output), "original_sequence_public_hash_masquerade")
    return {"result_hash_scope": "original_full_protocol_result", "result_hash_recomputed": False,
        "original_invocation_parent_and_caller_bound": True, "protocol_version": row["protocol_version"],
        "journal_output_hash_has_distinct_scope": True}


def _safe_journal(items):
    return [{"execution_id": str(item["request"].execution_id), "invocation_id": str(item["request"].invocation_id),
        "capability_id": item["request"].capability_id, "llm_name": item["request"].llm_name,
        "origin_kind": item["caller"].origin_kind.value, "status": item["result"].status.value,
        "effect_stage": item.get("effect_stage"), "uncertain_effect_must_not_replay": item.get("effect_stage") == "uncertain",
        "error_code": item["result"].error_code, "arguments_sha256": item["request"].arguments_hash,
        "output_sha256": sha(item["result"].output), "definition_sha256": item["grant"].definition_hash if item["grant"] else None,
        "original_effect_receipt_sha256": sha(item["effect"].model_dump(mode="json")) if item["effect"] else None,
        "original_provider_result_delivery": item["delivery"] is not None,
        "effect_hash_proof": item.get("effect_proof")} for item in items]


def _successful(items, name):
    return [item for item in items if item["request"].llm_name == name and item["result"].status.value == "succeeded"
        and item["caller"].origin_kind.value == "model"]


def _one(items, name, predicate=lambda item: True):
    values = [item for item in _successful(items, name) if predicate(item)]
    check(len(values) == 1, "required_original_" + name + "_missing_or_repeated")
    return values[0]


def _retained(owner):
    protocols = {item.protocol_id: sha(item.model_dump(mode="json")) for item in owner.app.sequence_protocols.list_protocols()}
    registry = owner.app.capability_registry.inspection_snapshot()
    tools = {item["capability_id"]: item["definition_hash"] for item in registry["tools"]}
    directory = registry["disclosure_directory"]
    check(directory["state"] == "completed" and directory["unresolved_revision"] is None, "original_directory_not_settled")
    catalog, _, rows = owner.sequence_managed_settings.frozen()
    materials = {entry.entry_ref: sha({"entry": entry.model_dump(mode="json"), "record": rows.get(entry.entry_ref)})
        for entry in catalog.entries}
    return {"protocols": protocols, "tools": tools, "managed_materials": materials,
        "directory_packages": {item["package_id"]: sha(item) for item in directory["packages"]},
        "directory_tools": {item["capability_id"]: sha(item) for item in directory["tools"]}}


def _preserved(owner):
    current = _retained(owner)
    ids = _case["ids"]
    permitted_new = {"protocols": {ids["wrapper_id"], ids["child_id"], ids["parent_id"]},
        "tools": {ids["tool_id"]}, "managed_materials": {"android:skill:" + ids["skill_id"], "android:mcp:" + ids["server_id"]},
        "directory_packages": {ids["package_id"]}, "directory_tools": {ids["tool_id"]}}
    for kind, rows in _case["original"].items():
        check(all(current[kind].get(key) == digest for key, digest in rows.items()), "existing_user_or_framework_" + kind + "_changed")
        check(set(current[kind]) - set(rows) <= permitted_new[kind], "unexpected_new_" + kind + "_created")
    return {"original_protocols_preserved": True, "original_tool_definitions_preserved": True,
        "original_skill_mcp_materials_preserved": True}


def _usage_context(owner, run_id):
    results = []
    seen = set()
    for row in _base["_state"]["observer"].snapshot()["records"]:
        if row["run_id"] != run_id or row["invocation_id"] in seen:
            continue
        seen.add(row["invocation_id"])
        snapshot = owner.app.xingshi_graph.prompt_snapshots.get_for_invocation(row["invocation_id"])
        if snapshot is None:
            results.append({"invocation_id": row["invocation_id"], "original_agent_prompt_snapshot": False})
            continue
        context = snapshot.context
        modules = {item.module_id.value: len(item.rendered_block.encode("utf-8")) for item in snapshot.modules}
        selected = context.selected if context is not None else []
        results.append({"invocation_id": row["invocation_id"], "original_agent_prompt_snapshot": True,
            "snapshot_sha256": snapshot.prompt_bundle_hash, "prompt_module_utf8_bytes": modules,
            "context_fragments": len(selected), "context_content_utf8_bytes": sum(len(item.fragment.content.encode("utf-8")) for item in selected),
            "formal_memory_fragment_count": sum(item.fragment.category == "formal_memory" for item in selected),
            "formal_memory_content_utf8_bytes": sum(len(item.fragment.content.encode("utf-8")) for item in selected
                if item.fragment.category == "formal_memory"),
            "context_omitted_count": context.omitted_count if context is not None else None,
            "context_character_limit_reached": context.character_limit_reached if context is not None else None,
            "context_token_limit_reached": context.token_limit_reached if context is not None else None,
            "generic_snapshot_not_provider_wire_or_billing_tokens": True})
    return results


def _author_ids(token):
    stem = "r" + token.replace("-", "")
    return {"package_id": "maintenance." + stem, "tool_id": "maintenance." + stem + ".double",
        "tool_name": "maintenance_double_" + stem[1:17], "wrapper_id": "android.maintenance." + stem + ".tool_wrapper",
        "child_id": "android.maintenance." + stem + ".script_child", "parent_id": "android.maintenance." + stem + ".script_parent",
        "skill_id": "maintenance_" + stem, "server_id": "maintenance_" + stem}


def _begin(bridge, payload):
    owner = _owner(bridge)
    required = {"profile", "token", "channel_id", "model_id", "catalog_sha256", "max_requests"}
    check(not _case and required <= set(payload) and set(payload) <= required | {"mcp_endpoint", "alarm_hour", "alarm_minute"}, "author_batch_inputs_invalid")
    token, profile = payload["token"], payload["profile"]
    check(str(uuid.UUID(token)) == token and profile in PROFILES, "author_batch_identity_invalid")
    identifiers = _author_ids(token)
    original = _retained(owner)
    check(not any(value in original["protocols"] or value in original["tools"] for value in identifiers.values()), "new_author_identity_collision")
    if profile == "standalone_mcp":
        check(isinstance(payload.get("mcp_endpoint"), str) and re.fullmatch(
            r"http://127\.0\.0\.1:([0-9]{4,5})/maintenance/" + re.escape(token) + r"/mcp", payload["mcp_endpoint"])
            and 1024 <= int(payload["mcp_endpoint"].split(":")[2].split("/")[0]) <= 65535, "explicit_loopback_fixture_endpoint_required")
    if profile == "phone_alarm":
        check(type(payload.get("alarm_hour")) is int and 0 <= payload["alarm_hour"] <= 23
            and type(payload.get("alarm_minute")) is int and 0 <= payload["alarm_minute"] <= 59, "explicit_phone_alarm_time_required")
    check("android:skill:" + identifiers["skill_id"] not in original["managed_materials"]
        and "android:mcp:" + identifiers["server_id"] not in original["managed_materials"], "new_managed_identity_collision")
    baseline = _base["_begin_live"](bridge, {key: payload[key] for key in ("channel_id", "model_id", "catalog_sha256", "max_requests")})
    steps = {"author_tool": ["tool_create", "tool_wrapper", "tool_directory", "tool_update", "tool_version_behavior", "tool_cleanup"],
        "author_ability": ["ability_create", "ability_update", "ability_version_behavior", "ability_capture", "ability_cleanup"],
        "standalone_skill": ["skill_create", "skill_use", "skill_cleanup"],
        "standalone_mcp": ["mcp_create", "mcp_use", "mcp_cleanup"],
        "full_materials": ["materials_import_export"], "phone_alarm": ["alarm_dispatch"]}[profile]
    _case.update(profile=profile, token=token, ids=identifiers, original=original, steps=steps,
        index=0, pending=None, reports=[], payload=payload, versions={}, owner_refs={})
    return {"profile": profile, "new_test_ids": identifiers, "stages": steps, "source_guard": baseline,
        "candidate_code_supplied_by_driver": False, "permissions_changed": False, "test_audit_and_sources_retained": True}


def _resume_record(owner, token, run, stage, status):
    from core.beichen_hub.contracts import MessagePayload, TextContentPart
    check(isinstance(run, str) and re.fullmatch(r"run_[a-f0-9]{32}", run), "resume_run_identifier_invalid")
    record = owner.formal_host.trusted_run(run, read_only=True)
    root = record.root_event.payload
    check(record.state.status.value == status and isinstance(root, MessagePayload) and len(root.content) == 1
        and isinstance(root.content[0], TextContentPart) and root.content[0].text == _prompt(stage, historical=True), "resume_original_run_or_objective_changed")
    session = record.root_event.session.session_id
    ui = json.loads(_ui.readMaintenanceOwnedSessionReceipt(session, token))
    check(ui["test_label_matches"] is True and ui["hidden"] is False and ui["message_count"] > 0, "resume_original_session_changed")
    _base["_state"]["sessions"].add(session)
    return record


def _resume(bridge, payload):
    owner = _owner(bridge)
    required = {"profile", "token", "channel_id", "model_id", "catalog_sha256", "max_requests",
        "resume_original_token", "resume_run_ids"}
    check(not _case and required <= set(payload) and set(payload) <= required | {"resume_failed_run_id"}, "resume_inputs_invalid")
    profile, token, current_token = payload["profile"], payload["resume_original_token"], payload["token"]
    check(profile in {"author_tool", "standalone_skill"} and str(uuid.UUID(token)) == token
        and str(uuid.UUID(current_token)) == current_token and token != current_token, "resume_identity_invalid")
    runs = payload["resume_run_ids"]
    check(isinstance(runs, list) and len(set(runs)) == len(runs), "resume_stage_prefix_invalid")
    tool_steps = ["tool_create", "tool_wrapper", "tool_directory", "tool_update", "tool_version_behavior", "tool_cleanup"]
    check(1 <= len(runs) <= 3 if profile == "author_tool" else len(runs) == 2, "resume_stage_prefix_invalid")
    previous = tool_steps[:len(runs)] if profile == "author_tool" else ["skill_create", "skill_use"]
    check((profile == "standalone_skill") == ("resume_failed_run_id" in payload), "resume_failed_stage_scope_invalid")
    original = _retained(owner)
    steps = tool_steps if profile == "author_tool" else ["skill_create", "skill_use", "skill_cleanup"]
    _case.update(profile=profile, token=token, ids=_author_ids(token), original=original, steps=steps,
        index=0, pending=None, reports=[], payload=payload, versions={}, owner_refs={})
    # Current-window preservation is established independently, never reconstructed from a host report.
    baseline = _base["_begin_live"](bridge, {key: payload[key] for key in ("channel_id", "model_id", "catalog_sha256", "max_requests")})
    for stage, run in zip(previous, runs):
        _resume_record(owner, token, run, stage, "completed")
        _case.update(pending=stage, pending_run_id=run)
        result = _verify(bridge, {"stage": stage, "run_id": run})
        result.update(readonly_previous_stage_reverification=True, old_provider_usage_reobserved=False)
    if profile == "standalone_skill":
        failed = payload["resume_failed_run_id"]
        _resume_record(owner, token, failed, "skill_cleanup", "failed")
        check(failed not in runs, "resume_failed_run_not_distinct")
        from mobile_sequence_framework_assets import STANDARD_GUIDE_IDS
        for item in _journal(owner, failed):
            name, arguments = item["request"].llm_name, item["request"].arguments
            check(item.get("effect_stage") != "uncertain" and item["result"].status.value not in {"uncertain", "timed_out", "confirmation_required"}
                and (name in {"beichen_describe_capability", "beichen_list_capabilities", "beichen_explore_package", "sequence_authoring_guide", "sequence_materials_describe"}
                    or name in {"beichen_protocol_registry_invoke", "beichen_sequence_run_protocol"} and arguments.get("protocol_id") in STANDARD_GUIDE_IDS),
                "resume_failed_cleanup_has_mutator_or_unknown_effect")
    ids = _case["ids"]
    mutable = {"protocols": {ids["wrapper_id"]} if len(runs) >= 2 else set(), "tools": {ids["tool_id"]},
        "directory_packages": {ids["package_id"]}, "directory_tools": {ids["tool_id"]}} if profile == "author_tool" else {"managed_materials": {"android:skill:" + ids["skill_id"]}}
    _case["original"] = {kind: {key: value for key, value in rows.items() if key not in mutable.get(kind, set())} for kind, rows in original.items()}
    _case["resume_source_read"] = profile == "standalone_skill"
    return {"profile": profile, "original_token": token, "source_guard": baseline,
        "reverified_completed_stages": previous, "remaining_stages": steps[len(previous):],
        "old_model_or_effect_replayed": False, "pre_resume_preservation_claimed": False,
        "candidate_code_supplied_by_driver": False, "permissions_changed": False}


def _passive_material():
    from mobile_sequence_full_materials import FORMAT
    binary = bytes(range(256)) * 2
    files = {"nested/root.json": b'{"passive_fixture":true,"child_version":"1.0.0"}',
        "nested/child/descriptor.json": b'{"passive_fixture":true,"kind":"script","version":"1.0.0"}',
        "nested/child/resources/all-bytes.bin": binary}
    members = [{"member_id": "root", "kind": "protocol", "source_ref": "passive:maintenance:root", "source_version": "1.0.0",
        "definition_path": "nested/root.json", "files": ["nested/root.json"], "dependencies": ["child"]},
        {"member_id": "child", "kind": "script", "source_ref": "passive:maintenance:child", "source_version": "1.0.0",
         "definition_path": "nested/child/descriptor.json", "files": sorted(path for path in files if path.startswith("nested/child/")), "dependencies": []}]
    manifest = {"format": FORMAT, "root": "root", "members": members,
        "files": [{"path": path, "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()} for path, raw in sorted(files.items())]}
    payload = {"manifest": manifest, "files": [{"path": path, "content_base64": base64.b64encode(raw).decode("ascii")} for path, raw in sorted(files.items())]}
    return payload, files


def _prompt(stage, *, historical=False):
    ids = _case["ids"]
    prefix = ("这是本人明确授权的安卓原生维护验收。请通过当前指南和原实际工具完成，不要仅口头声称成功。"
        "先以当前 beichen_describe_capability 原 D2 完整描述取得精确参数，必要时读当前序轨指南；不要沿用旧版本摘要。"
        "只写下面本轮唯一测试 ID，不改任何已有用户工具、能力、Skill、MCP、模型、人格、星识或权限；不读私人记忆。"
        "如需确认请走原确认界面等待本人，不构造批准字段、不反复提交未知结果。不要猜 API 参数，错误以原原因报告。"
        "保留本轮源码和审计，不 SQL 清理、不移除文件。当前阶段完成后简短说明实际结果并结束本 Run，待下一阶段。\n")
    objectives = {
        "tool_create": f"读 beichen_tools_guide。自行编写一个独立本地 isolated_python 工具及真实 unittest：package_id={ids['package_id']}，"
            f"capability_id={ids['tool_id']}，llm_name={ids['tool_name']}，version=1.0.0。输入/输出均 object，只有必填 integer value，"
            "行为返回 value 的二倍。你自行写代码和测试，通过原 save/validate/test/register 链登记。不要写或发布能力，不直接执行本阶段新工具。",
        "tool_wrapper": f"读 sequence_authoring_guide owners/workflow，当前工具 {ids['tool_id']} 已由上阶段登记。"
            f"读取新 D2 并真实调用 {ids['tool_name']} 输入 value=4，要求实际 value=8。自行编写 version=1.0.0 的能力 {ids['wrapper_id']}，"
            "只用一个 TOOL 节点调用该 exact 当前工具，typed tool_argument_bindings 把 value 输入给原工具，OUTPUT 结束。"
            "通过原 save/validate/test/publish 链发布并用 canonical beichen_protocol_registry_invoke 输入 value=4 调用，实际 value=8。",
        "tool_directory": f"读 beichen_tools_read_directory 和 rearrange_directory 当前完整 schema/revision。"
            f"仅变更本轮 {ids['tool_id']} 的可变披露目录引用或本轮 package {ids['package_id']} 的显示分类（添加 Maintenance 标签）。"
            "必须是纯目录操作，不改执行候选、source_path、entrypoint、Definition 或 registry，不影响任何其他目录项。"
            f"然后真实调用原已发布能力 {ids['wrapper_id']}，value=4，要求仍 value=8。不得重新发布/登记工具或能力。",
        "tool_update": f"读当前 beichen_tools_guide 和 read_registration 精确 revision。自行编写相同 package/capability/llm_name 的 fresh 不可变版本 1.0.1："
            f"{ids['package_id']} / {ids['tool_id']} / {ids['tool_name']}。行为改为 value 的三倍且更新描述与真实 unittest，"
            "走原 save/validate/test/register CAS 链，不覆盖旧源码，不修改旧能力。本阶段登记后结束以便原 idle 目录刷新。",
        "tool_version_behavior": f"取得当前新 D2 调用 {ids['tool_name']} value=4，应实际 value=12；"
            f"再真实调用原未修改 TOOL 能力 {ids['wrapper_id']} value=4，本次新 Run 使用当前工具目录，也应实际 value=12。"
            "不重发或修改能力定义；旧已披露 catalog 的历史工具实现另有独立保留合同，不能冒称本次新 Run 仍使用旧 catalog。",
        "tool_cleanup": f"读原 registration/lifecycle 精确 current revision，仅通过原 CAS set_registration_enabled 禁用本轮 package {ids['package_id']}，"
            f"并通过 sequence_authoring_set_enabled 禁用本轮能力 {ids['wrapper_id']}，保留全部版本、源码、审批、调用审计；不删文件/用户内容。",
        "ability_create": f"读 sequence_authoring_guide 完整 owners/workflow。自行编写 fresh version=1.0.0 SCRIPT 能力 {ids['child_id']}，"
            "object integer value 输入，原 isolated_python 计算 value 二倍并有真实 unittest。走原 save/validate/test/publish。"
            f"再自行编写父能力 {ids['parent_id']} version=1.0.0，只 PROTOCOL 调该 child 精确 version=1.0.0，typed input_bindings传 value，"
            "OUTPUT 结束。父也走原完整发布链并调用父 value=4，实际结果8。不要 latest、不改其他能力。",
        "ability_update": f"读当前 sequence_authoring_guide；只为 child {ids['child_id']} 自行编写新不可变 version=1.0.1，SCRIPT 行为三倍与新的真实 unittest，"
            "原完整测试/发布链，不改父定义或旧pin/源码。登记后结束待原 idle 边界。",
        "ability_version_behavior": f"新 D2 真实调用 child {ids['child_id']} value=4 应12；真实调用旧父 {ids['parent_id']} value=4 应8，"
            "保留原父 exact child 1.0.0 pin，不重发布父，不伪造输出。",
        "ability_capture": f"读 sequence_authoring_guide resources/materials_capture/materials_export。对原父 {ids['parent_id']} 的当前 exact version/hash "
            "调用原 materials_capture，闭包必须保留嵌套旧 child 1.0.0 及真实测试/资源而不是 child latest 1.0.1。"
            "导出该 snapshot 为本会话私有普通 ZIP 附件；不增加审批或执行信任，不改任何源。",
        "ability_cleanup": f"读 lifecycle，原 CAS set_enabled 仅禁用本轮父 {ids['parent_id']} 与 child {ids['child_id']}，"
            "保留所有旧版本/source/material snapshot/审批/审计，不删文件、不改他人能力。",
        "skill_create": f"读 sequence_authoring_guide owners 和 put_skill 当前 D2。自行编写 Skill {ids['skill_id']}，enabled=true，"
            "固定指令对 integer value 只返回两倍的 JSON object {value:integer}，result_format=json，声明 exact input/output schema 与 argument_bindings，"
            "descriptor_refs=[]，不注册成熟工具或发布能力，不配置 MCP。通过原 put_skill CAS 保存，并记录实际 immutable interface_ref。保存后结束等原 idle 边界。",
        "skill_use": "读 sequence_materials_describe 的当前 schema，从刚保存的 exact owner_ref 读取 immutable owner_version，再原 sequence_materials_use "
            "输入 value=4，实际 typed JSON value=8。不要先注册成熟工具或能力。原 Skill 子模型仍走当前本人模型和原权限。exact owner_ref="
            + str(_case["owner_refs"].get("skill", "unavailable")),
        "skill_cleanup": f"读 owners 的实际 managed revision，原 put_skill CAS 仅将本轮 skill_id={ids['skill_id']} 改为 enabled=false。"
            "完整保留本轮固定指令、输入/输出合同、参数绑定、descriptor_refs 和其他字段，保留所有旧 interface/material、批准与调用审计，不删 source，不改他人。",
        "mcp_create": f"读 sequence_authoring_guide owners 和 sequence_authoring_put_mcp 当前 D2。为本轮 server_id={ids['server_id']}，"
            f"endpoint={_case['payload'].get('mcp_endpoint')} 提交 credential-free MCP enabled=true 配置，工具名 maintenance_double，"
            "说明纯数字 value*2；官方 SDK list_tools 的精确 input_schema（须保留 title）为："
            + _base["canonical"](MCP_FIXTURE_INPUT_SCHEMA) + "。SDK 未发布 outputSchema；本地 output_schema 仅为必填 integer value 的object，对应 structuredContent。"
            "用 actual managed expected_revision CAS，tools[0].timeout_ms=10000，不 bearer/headers/key/approval字段，不先connect。"
            "精读D2后提交一次put_mcp，由原Executor提出本次 CONNECTOR_MANAGE 本人 core 人工确认，等待原结果，不先寻求另一个grant。无资格/拒绝则明确报告，不自动grant，未知不重交。保存后结束，不注册成熟工具/能力。",
        "mcp_use": "读 sequence_materials_describe exact owner_ref，再原 sequence_materials_use exact owner_version+value=4，"
            "真正调用本人批准本轮临时官方 SDK loopback fixture，应 mcp_structured.value=8/mcp_is_error=false。"
            "不要成熟工具或能力登记，不网络fallback。exact owner_ref=" + str(_case["owner_refs"].get("mcp", "unavailable")),
        "mcp_cleanup": f"读 owners 的实际 managed revision，原 sequence_authoring_put_mcp CAS 仅将本轮 server_id={ids['server_id']} 改为 enabled=false，"
            "保留同一 endpoint、工具契约和其他字段。仍须走原逐次人工 core CONNECTOR_MANAGE 确认，不自动grant或连接、不读凭据。"
            "保留全部历史材料、批准和调用审计，不删 source，不改其他服务；本人拒绝或无资格则明确报告待本人管理，不绕过确认。",
        "materials_import_export": "读 sequence_authoring_guide resources 和 materials_import/export 当前 schema。以下是明确被动测试向量，"
            "不是你的代码作品或执行批准，含嵌套 exact 1.0.0 成员及全部256字节值的二进制。原 materials_import 完整保留，每个byte/hash/path不能改，"
            "再用实际返回的 snapshot_id 原 materials_export 私有 ZIP 附件，filename=maintenance-passive-materials.zip。"
            "不成熟登记、不执行、不修改已有材料。提供完整 request：" + _base["canonical"](_passive_material()[0]),
        "alarm_dispatch": f"读 android_phone_alarm_set 当前 D2，设置本人明确指定本轮闹钟 {str(_case['payload'].get('alarm_hour')).zfill(2)}:"
            f"{str(_case['payload'].get('alarm_minute')).zfill(2)}，标签 Maintenance {_case['token'][:8]}。"
            "走原手机权限/确认界面并让本人看到 Clock 处理请求；不自行grant权限，不假native结果。不重复未决提交。"
            "这是单次下一次闹铃，weekdays=[]，不要设置任何每周重复。"
            "只能报告 request_dispatched，不声称已经保存或会响。测试原闹钟结果会保留，由本人在 Clock 管理。",
    }
    extra = ""
    if stage == "skill_cleanup" and not historical:
        extra = ("先用 beichen_describe_capability(name=sequence_materials_describe,target_kind=tool) 和 "
            "beichen_describe_capability(name=sequence_authoring_put_skill,target_kind=tool) 获取当前原 D2。"
            "对已创建的 exact owner_ref/version 用 sequence_materials_describe include_source=true 读取当前原 authoring_source 与同一快照 expected_revision；"
            "完整复制其真实字段，仅 enabled 改 false，并使用该 expected_revision CAS。不要从记忆猜固定指令或反复列目录；"
            "字段以当前真实 schema 为准，不把 source_is_authority 当批准。exact owner_ref=" + str(_case["owner_refs"].get("skill", "unavailable")))
    return prefix + objectives[stage] + extra


def _plan(bridge):
    _owner(bridge)
    check(_case and _case["pending"] is None, "author_stage_previous_result_unknown")
    if _case["index"] == len(_case["steps"]):
        return {"done": True}
    stage = _case["steps"][_case["index"]]
    _case["pending"] = stage
    return {"done": False, "stage": stage, "prompt": _prompt(stage)}


def _stages(items, prefix, *, target_key, target, terminal):
    end = _one(items, prefix + terminal, lambda item: isinstance(item["result"].output, dict) and item["result"].output.get(target_key) == target)
    check(prefix in {"beichen_tools_", "sequence_authoring_"}, "original_author_owner_invalid")
    terminal_output = end["result"].output
    candidate_id = terminal_output.get("candidate_id") if prefix == "sequence_authoring_" else end["request"].arguments.get("candidate_id")
    check(isinstance(candidate_id, str) and candidate_id, "original_terminal_candidate_missing")
    check(terminal_output.get("candidate_id") == candidate_id or
        (prefix == "beichen_tools_" and "candidate_id" not in terminal_output), "original_terminal_candidate_changed")
    names = [prefix + name for name in ("save_candidate", "validate_candidate", "test_candidate", terminal)]
    selected = [_one(items, name, lambda item: isinstance(item["result"].output, dict) and item["result"].output.get("candidate_id") == candidate_id
        and (name != prefix + "validate_candidate" or item["result"].output.get("valid") is True)) for name in names[:-1]] + [end]
    if prefix == "beichen_tools_":
        check(all(item["request"].arguments.get("candidate_id") == candidate_id for item in selected[1:]),
            "original_author_candidate_arguments_changed")
    else:
        freeze_ref = selected[1]["result"].output.get("freeze_ref")
        check(selected[1]["request"].arguments.get("candidate_id") == candidate_id,
            "original_author_candidate_arguments_changed")
        check(isinstance(freeze_ref, str) and freeze_ref and all(value == freeze_ref for value in (
            selected[2]["request"].arguments.get("freeze_ref"), selected[2]["result"].output.get("freeze_ref"),
            end["request"].arguments.get("freeze_ref"))), "original_author_freeze_changed")
        check(terminal_output.get("publication_state") == "published" and terminal_output.get("activation") == "active",
            "original_publication_not_activated")
    check([items.index(item) for item in selected] == sorted(items.index(item) for item in selected), "original_author_stage_order_changed")
    test_output = selected[2]["result"].output
    check(test_output.get("test_state") == "passed" if prefix == "beichen_tools_"
        else test_output.get("isolated_test") == "passed", "actual_original_isolated_tests_missing")
    return end, {"candidate_id": candidate_id, "original_stages": names,
        "model_authored_candidate": True, "observer_supplied_candidate_code": False,
        "original_test_scope": test_output.get("test_scope", "isolated_python_unittest")
            if prefix == "sequence_authoring_" else "isolated_python_unittest",
        "original_test_report_sha256": sha(selected[2]["result"].output)}


def _invoke(items, protocol_id, expected):
    values = [item for name in ("beichen_protocol_registry_invoke", "beichen_sequence_run_protocol")
        for item in _successful(items, name) if item["request"].arguments == {"protocol_id": protocol_id, "input": {"value": 4}}]
    check(len(values) == 1, "required_original_protocol_invoke_missing_or_repeated")
    item = values[0]
    output = item["result"].output
    check(isinstance(output, dict) and output.get("status") == "completed"
        and any(step.get("output") == {"value": expected} for step in output.get("steps", [])), "actual_original_protocol_behavior_missing")
    return item


def _guide(items, name):
    check(_successful(items, name), "model_did_not_read_current_authoring_guide")


def _check_requested_tools(owner, items, stage):
    ids = _case["ids"]
    reads = {"beichen_explore_package", "beichen_list_capabilities", "beichen_describe_capability",
        "beichen_protocol_registry_list", "beichen_protocol_registry_describe", "beichen_request_input",
        "beichen_tools_guide", "beichen_tools_inspect_candidate", "beichen_tools_read_registration",
        "beichen_tools_read_directory", "sequence_authoring_guide", "sequence_authoring_inspect_candidate",
        "sequence_authoring_lifecycle", "sequence_materials_describe",
        "xsy_ledger_write", "xsy_ledger_query", "xsy_ledger_clear"}
    tool_author = {"beichen_tools_" + name for name in
        ("save_candidate", "validate_candidate", "test_candidate", "register_candidate")}
    sequence_author = {"sequence_authoring_" + name for name in
        ("save_candidate", "validate_candidate", "test_candidate", "publish_candidate")}
    allowed = {
        "tool_create": tool_author, "tool_update": tool_author,
        "tool_wrapper": sequence_author | {ids["tool_name"], "beichen_protocol_registry_invoke"},
        "tool_directory": {"beichen_tools_rearrange_directory", "beichen_protocol_registry_invoke"},
        "tool_version_behavior": {ids["tool_name"], "beichen_protocol_registry_invoke"},
        "tool_cleanup": {"beichen_tools_set_registration_enabled", "sequence_authoring_set_enabled"},
        "ability_create": sequence_author | {"beichen_protocol_registry_invoke"},
        "ability_update": sequence_author, "ability_version_behavior": {"beichen_protocol_registry_invoke"},
        "ability_capture": {"sequence_authoring_materials_capture", "sequence_authoring_materials_export"},
        "ability_cleanup": {"sequence_authoring_set_enabled"},
        "skill_create": {"sequence_authoring_put_skill"}, "skill_use": {"sequence_materials_use"},
        "skill_cleanup": {"sequence_authoring_put_skill"}, "mcp_create": {"sequence_authoring_put_mcp"},
        "mcp_use": {"sequence_materials_use"}, "mcp_cleanup": {"sequence_authoring_put_mcp"},
        "materials_import_export": {"sequence_authoring_materials_import", "sequence_authoring_materials_export"},
        "alarm_dispatch": {"android_phone_alarm_set"}}[stage] | reads
    protocol_ids = {ids["wrapper_id"]} if stage.startswith("tool_") else {ids["child_id"], ids["parent_id"]}
    for item in items:
        if item["result"].status.value != "succeeded":
            continue
        request = item["request"]
        if item["caller"].origin_kind.value == "ability_protocol":
            check(request.capability_id == ids["tool_id"] and stage in {"tool_wrapper", "tool_directory", "tool_version_behavior"},
                "unexpected_protocol_tool_child")
            continue
        from mobile_sequence_framework_assets import STANDARD_GUIDE_IDS
        standard_guide_read = request.llm_name in {"beichen_protocol_registry_invoke", "beichen_sequence_run_protocol"} and request.arguments.get("protocol_id") in STANDARD_GUIDE_IDS
        requested_protocol = request.llm_name == "beichen_sequence_run_protocol" and request.arguments.get("protocol_id") in protocol_ids and "beichen_protocol_registry_invoke" in allowed
        check(request.llm_name in allowed or standard_guide_read or requested_protocol, "unexpected_successful_model_tool")
        if request.llm_name.startswith("beichen_tools_") and request.llm_name in tool_author:
            material = request.arguments.get("candidate")
            if material is None:
                candidate_id = request.arguments.get("candidate_id")
                material = owner.app.mobile_beichen_tool_authoring._candidate(candidate_id)[0].model_dump(mode="json")
            check(material["package"]["package_id"] == ids["package_id"] and len(material["tools"]) == 1
                and material["tools"][0]["definition"]["capability_id"] == ids["tool_id"]
                and material["tools"][0]["definition"]["llm_name"] == ids["tool_name"], "unexpected_authored_tool_identity")
        if request.llm_name in sequence_author:
            definition = request.arguments.get("definition")
            if definition is None:
                candidate_id = item["result"].output["candidate_id"]
                definition = owner.app.mobile_sequence_authoring._candidate(candidate_id)[1].model_dump(mode="json")
            check(definition["protocol_id"] in protocol_ids, "unexpected_authored_protocol_identity")
        if request.llm_name in {"beichen_protocol_registry_invoke", "beichen_sequence_run_protocol"}:
            from mobile_sequence_framework_assets import STANDARD_GUIDE_IDS
            check(request.arguments.get("protocol_id") in protocol_ids | set(STANDARD_GUIDE_IDS), "unrequested_protocol_invoked")
        if request.llm_name == "beichen_tools_rearrange_directory":
            changes = request.arguments["changes"]
            check(all(row["package_id"] == ids["package_id"] for row in changes.get("packages", []))
                and all(row["capability_id"] == ids["tool_id"] for row in changes.get("tools", [])), "directory_modified_other_user_items")
        if request.llm_name == "sequence_authoring_set_enabled":
            check(request.arguments.get("protocol_id") in protocol_ids and request.arguments.get("enabled") is False,
                "cleanup_changed_unrequested_protocol")
        if request.llm_name == "beichen_tools_set_registration_enabled":
            check(request.arguments.get("package_id") == ids["package_id"] and request.arguments.get("enabled") is False,
                "cleanup_changed_unrequested_tool_package")
        if request.llm_name in {"sequence_authoring_put_skill", "sequence_authoring_put_mcp"}:
            key = "skill_id" if request.llm_name.endswith("skill") else "server_id"
            check(request.arguments.get(key) == ids[key], "unrequested_standalone_material_written")
            if key == "server_id":
                check(request.arguments.get("endpoint") == _case["payload"]["mcp_endpoint"]
                    and [tool.get("name") for tool in request.arguments.get("tools", [])] == ["maintenance_double"],
                    "unrequested_mcp_fixture_route_or_tool")


def _managed_material(owner, kind):
    catalog, _, rows = owner.sequence_managed_settings.frozen()
    key = "skill_id" if kind == "skill" else "server_id"
    ref = "android:" + kind + ":" + _case["ids"][key]
    entries = [entry for entry in catalog.entries if entry.entry_ref == ref]
    check(len(entries) == 1 and ref in rows, "original_managed_material_missing")
    entry = entries[0].model_dump(mode="json", exclude={"desired_enabled"})
    return entries[0].desired_enabled, sha({"entry": entry, "projection": rows[ref]["projection"]})


def _protocol(owner, identifier):
    value = owner.app.sequence_protocols.get(identifier)
    check(value is not None, "actual_published_protocol_missing")
    return value


def _archive(owner, run_id, item, expected_files=None, expected_snapshot=None):
    exported = item["result"]
    check(isinstance(exported.output, dict) and exported.output.get("execution_trust") is False
        and exported.output.get("registered") is False and len(exported.response_attachments) == 1,
        "original_private_material_attachment_missing")
    attachment = exported.response_attachments[0]
    snapshot_id = exported.output["snapshot_id"]
    material = owner.app.mobile_sequence_authoring.full_materials
    manifest, files = material.read(snapshot_id)
    check((expected_snapshot is None or snapshot_id == expected_snapshot)
        and (expected_files is None or files == expected_files), "passive_complete_material_bytes_changed")
    path = owner.app.project_root / "documents/deliveries" / (attachment.attachment_id + ".bin")
    check(not any(parent.is_symlink() for parent in (path, path.parent, path.parent.parent))
        and path.resolve().parent == (owner.app.project_root.resolve() / "documents/deliveries")
        and path.is_file() and path.stat().st_size <= 9 * 1024 * 1024, "owned_document_attachment_budget_invalid")
    with path.open("rb") as stream:
        raw = stream.read(9 * 1024 * 1024 + 1)
    check(len(raw) <= 9 * 1024 * 1024 and attachment.metadata.get("source") == "android_ordinary_document"
        and attachment.metadata.get("sha256") == hashlib.sha256(raw).hexdigest(), "original_document_attachment_hash_changed")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        info = archive.infolist()
        check(len(info) == len(files) + 1 and sum(value.file_size for value in info) <= 9 * 1024 * 1024
            and {value.filename for value in info} == {"snapshot_manifest.json", *("materials/" + name for name in files)}, "material_zip_closure_changed")
        check(json.loads(archive.read("snapshot_manifest.json")) == manifest
            and all(archive.read("materials/" + name) == value for name, value in files.items()), "material_zip_bytes_changed")
    deliveries = owner.app.runtime.inspect_run_responses(run_id)
    attached = [(delivery, part.attachment) for delivery in deliveries if delivery.response is not None
        for part in delivery.response.items if getattr(part, "kind", None) == "attachment" and part.attachment.attachment_id == attachment.attachment_id]
    check(len(attached) == 1 and attached[0][0].status.value == "delivered"
        and attached[0][1] == attachment, "actual_original_run_delivery_attachment_missing")
    response = str(attached[0][0].response_id)
    session = owner.formal_host.trusted_run(run_id, read_only=True).root_event.session.session_id
    ui = json.loads(_ui.readMaintenanceAttachmentReceipt(session, response, attachment.attachment_id))
    check(ui.get("session_id") == session and ui.get("original_delivery_session") == session
        and ui.get("attachment_id") == attachment.attachment_id and ui.get("response_id") == response
        and ui.get("original_attachment_count") == 1 and ui.get("size_bytes") == attachment.size_bytes,
        "actual_native_ui_attachment_receipt_missing")
    return {"snapshot_id": snapshot_id, "manifest_sha256": sha(manifest), "member_count": len(manifest["members"]),
        "file_count": len(files), "file_bytes": sum(map(len, files.values())), "all_binary_and_nested_bytes_match": True,
        "original_executor_attachment_id": attachment.attachment_id, "original_run_delivery_response_id": response,
        "original_run_delivery_and_native_ui_ack": True, "execution_trust_transferred": False,
        "exported_zip_sha256": hashlib.sha256(raw).hexdigest(), "member_versions": [{"kind": member["kind"],
            "source_ref": member["source_ref"], "source_version": member["source_version"]} for member in manifest["members"]]}


def _verify(bridge, payload):
    owner = _owner(bridge)
    check(set(payload) == {"stage", "run_id"} and payload["stage"] == _case.get("pending")
        and payload["run_id"] == _case.get("pending_run_id"), "author_stage_result_mismatch")
    stage, ids, run_id = payload["stage"], _case["ids"], payload["run_id"]
    items = _journal(owner, run_id)
    unsafe = [item for item in items if item.get("effect_stage") == "uncertain"
        or item["result"].status.value in {"uncertain", "timed_out", "confirmation_required"}]
    check(not unsafe, "author_original_effect_pending_no_replay")
    _check_requested_tools(owner, items, stage)
    facts = {}
    if stage in {"tool_create", "tool_update"}:
        _guide(items, "beichen_tools_guide")
        end, facts = _stages(items, "beichen_tools_", target_key="package_id", target=ids["package_id"], terminal="register_candidate")
        expected_version = "1.0.0" if stage == "tool_create" else "1.0.1"
        check(end["result"].output["version"] == expected_version and end["result"].output["tool_ids"] == [ids["tool_id"]], "actual_tool_identity_or_version_changed")
        provider = owner.app.mobile_beichen_tool_authoring
        actual = provider._registration(ids["package_id"])
        check(actual["catalog_loaded"] and actual["enabled"] and actual["state"] == "completed", "actual_registered_tool_not_available")
        check(actual["candidate_id"] == facts["candidate_id"] and actual["version"] == expected_version,
            "actual_current_registration_not_original_candidate")
        candidate, _ = provider._candidate(actual["candidate_id"])
        tool = candidate.tools[0]
        check(tool.definition.llm_name == ids["tool_name"], "actual_registered_tool_name_changed")
        _case["versions"][expected_version] = {"candidate_id": actual["candidate_id"], "definition_hash": tool.definition.definition_hash,
            "candidate_sha256": sha(candidate.model_dump(mode="json"))}
        if expected_version == "1.0.1":
            check(_case["versions"]["1.0.0"]["definition_hash"] != tool.definition.definition_hash, "behavioral_version_has_unchanged_definition")
        facts.update(version=expected_version, original_registration_sha256=sha(actual), definition_sha256=tool.definition.definition_hash)
    elif stage == "tool_wrapper":
        _guide(items, "sequence_authoring_guide")
        end, facts = _stages(items, "sequence_authoring_", target_key="protocol_id", target=ids["wrapper_id"], terminal="publish_candidate")
        current = _one(items, ids["tool_name"], lambda item: item["request"].arguments == {"value": 4})
        check(current["result"].output == {"value": 8}, "actual_current_tool_v1_behavior_missing")
        invoke = _invoke(items, ids["wrapper_id"], 8)
        child = [item for item in items if item["caller"].origin_kind.value == "ability_protocol"
            and item["caller"].parent_operation_id == str(invoke["request"].execution_id) and item["request"].capability_id == ids["tool_id"]]
        check(len(child) == 1 and child[0]["result"].output == {"value": 8}, "actual_original_ability_tool_child_missing")
        definition = _protocol(owner, ids["wrapper_id"])
        check(sum(node.node_type.value == "tool" for node in definition.nodes) == 1, "wrapper_does_not_use_original_tool_node")
        _case["wrapper_sha256"] = sha(definition.model_dump(mode="json"))
        _case["wrapper_catalog"] = (child[0]["request"].catalog_generation, child[0]["request"].catalog_hash)
        facts.update(original_tool_child_execution_id=str(child[0]["request"].execution_id), exact_wrapper_definition_sha256=_case["wrapper_sha256"])
    elif stage in {"tool_directory", "tool_version_behavior"}:
        if stage == "tool_directory":
            directory = _one(items, "beichen_tools_rearrange_directory")
            check(not _successful(items, "beichen_tools_register_candidate") and not _successful(items, "sequence_authoring_publish_candidate"), "directory_mutated_execution_definition")
            facts["directory_receipt_sha256"] = sha(directory["result"].output)
        else:
            current = _one(items, ids["tool_name"], lambda item: item["request"].arguments == {"value": 4})
            check(current["result"].output == {"value": 12} and current["grant"].definition_hash == _case["versions"]["1.0.1"]["definition_hash"], "actual_current_behavioral_tool_v2_missing")
            facts["actual_current_tool_value"] = 12
        check(sha(_protocol(owner, ids["wrapper_id"]).model_dump(mode="json")) == _case["wrapper_sha256"], "original_wrapper_definition_or_pin_changed")
        expected = 8 if stage == "tool_directory" else 12
        invoke = _invoke(items, ids["wrapper_id"], expected)
        child = [item for item in items if item["caller"].origin_kind.value == "ability_protocol"
            and item["caller"].parent_operation_id == str(invoke["request"].execution_id) and item["request"].capability_id == ids["tool_id"]]
        check(len(child) == 1 and child[0]["result"].output == {"value": expected}
            and (child[0]["request"].catalog_generation, child[0]["request"].catalog_hash)
                == (invoke["request"].catalog_generation, invoke["request"].catalog_hash), "current_run_tool_catalog_or_actual_behavior_changed")
        facts.update(actual_unchanged_wrapper_value=expected, original_tool_child_execution_id=str(child[0]["request"].execution_id),
            current_run_catalog_used=True, historical_retained_catalog_execution_claimed=False)
    elif stage in {"ability_create", "ability_update"}:
        _guide(items, "sequence_authoring_guide")
        end, facts = _stages(items, "sequence_authoring_", target_key="protocol_id", target=ids["child_id"], terminal="publish_candidate")
        expected_version = "1.0.0" if stage == "ability_create" else "1.0.1"
        child = _protocol(owner, ids["child_id"])
        check(child.version == expected_version and any(node.node_type.value == "script" for node in child.nodes), "actual_script_publication_identity_changed")
        _case["versions"][expected_version] = {"definition_hash": sha(child.model_dump(mode="json")), "candidate_id": end["result"].output["candidate_id"]}
        if stage == "ability_create":
            _stages(items, "sequence_authoring_", target_key="protocol_id", target=ids["parent_id"], terminal="publish_candidate")
            parent = _protocol(owner, ids["parent_id"])
            nodes = [node for node in parent.nodes if node.node_type.value == "protocol"]
            check(len(nodes) == 1 and nodes[0].metadata["android_protocol_binding_v1"]["protocol_id"] == ids["child_id"]
                and nodes[0].metadata["android_protocol_binding_v1"]["version"] == "1.0.0", "exact_nested_child_v1_pin_missing")
            _invoke(items, ids["parent_id"], 8)
            _case["parent_sha256"] = sha(parent.model_dump(mode="json"))
            facts.update(actual_parent_value=8, exact_parent_definition_sha256=_case["parent_sha256"])
        else:
            check(_case["versions"]["1.0.0"]["definition_hash"] != _case["versions"]["1.0.1"]["definition_hash"], "behavioral_child_definition_unchanged")
        facts["version"] = expected_version
    elif stage == "ability_version_behavior":
        _invoke(items, ids["child_id"], 12)
        _invoke(items, ids["parent_id"], 8)
        check(sha(_protocol(owner, ids["parent_id"]).model_dump(mode="json")) == _case["parent_sha256"], "nested_parent_pin_changed")
        facts.update(actual_current_child_value=12, actual_old_parent_value=8, original_nested_child_v1_pin_preserved=True)
    elif stage == "ability_capture":
        captured = _one(items, "sequence_authoring_materials_capture", lambda item: item["request"].arguments.get("protocol_id") == ids["parent_id"])
        snapshot = captured["result"].output["snapshot_id"]
        exported = _one(items, "sequence_authoring_materials_export", lambda item: item["request"].arguments.get("snapshot_id") == snapshot)
        facts = _archive(owner, run_id, exported, expected_snapshot=snapshot)
        children = [member for member in facts["member_versions"] if member["kind"] == "protocol" and member["source_ref"] == ids["child_id"]]
        check(len(children) == 1 and children[0]["source_version"] == _case["versions"]["1.0.0"]["definition_hash"],
            "captured_nested_closure_used_latest_instead_of_pin")
        facts["nested_exact_pin_not_latest"] = True
    elif stage in {"tool_cleanup", "ability_cleanup"}:
        protocols = [ids["wrapper_id"]] if stage == "tool_cleanup" else [ids["parent_id"], ids["child_id"]]
        for identifier in protocols:
            _one(items, "sequence_authoring_set_enabled", lambda item: item["request"].arguments.get("protocol_id") == identifier
                and item["request"].arguments.get("enabled") is False)
            head = owner.app.sequence_activation_owner.lifecycle(protocol_id=identifier)["items"]
            check(len(head) == 1 and head[0]["state"] == "disabled" and head[0]["history_preserved"], "test_protocol_cleanup_not_exact_retained_disable")
        if stage == "tool_cleanup":
            _one(items, "beichen_tools_set_registration_enabled", lambda item: item["request"].arguments.get("package_id") == ids["package_id"]
                and item["request"].arguments.get("enabled") is False)
            head = owner.app.mobile_beichen_tool_authoring._registration(ids["package_id"])
            check(head["enabled"] is False and head["history_preserved"], "test_tool_cleanup_not_retained_disable")
            for version in _case["versions"].values():
                actual, _ = owner.app.mobile_beichen_tool_authoring._candidate(version["candidate_id"])
                check(sha(actual.model_dump(mode="json")) == version["candidate_sha256"], "retained_old_tool_candidate_changed")
        facts.update(test_registrations_disabled_only=True, user_materials_not_deleted=True, history_and_audit_preserved=True)
    elif stage in {"skill_create", "mcp_create"}:
        _guide(items, "sequence_authoring_guide")
        kind = "skill" if stage == "skill_create" else "mcp"
        name = "sequence_authoring_put_" + kind
        id_key = "skill_id" if kind == "skill" else "server_id"
        created = _one(items, name, lambda item: item["request"].arguments.get(id_key) == ids[id_key])
        output = created["result"].output
        ref = output["interface_ref"] if kind == "skill" else output["interfaces"][0]["interface_ref"]
        binding = owner.sequence_managed_nodes.resolve_tool_binding(ref)
        check(binding is not None and binding.public_metadata["kind"] == kind
            and not _successful(items, "beichen_tools_register_candidate") and not _successful(items, "sequence_authoring_publish_candidate"),
            "standalone_material_was_not_independently_saved")
        _case["owner_refs"][kind] = ref
        enabled, material_sha = _managed_material(owner, kind)
        check(enabled is True, "standalone_material_not_enabled")
        _case.setdefault("managed_versions", {})[kind] = material_sha
        facts.update(owner_ref=ref, owner_version=binding.owner_version, mature_registration_required=False,
            original_author_receipt_sha256=sha(output), manual_connector_confirmation_required=kind == "mcp")
    elif stage in {"skill_use", "mcp_use"}:
        kind = "skill" if stage == "skill_use" else "mcp"
        ref = _case["owner_refs"][kind]
        described = _one(items, "sequence_materials_describe", lambda item: item["request"].arguments.get("owner_ref") == ref)
        used = _one(items, "sequence_materials_use", lambda item: item["request"].arguments.get("owner_ref") == ref)
        check(used["request"].arguments == {"owner_ref": ref, "owner_version": described["result"].output["owner_version"], "arguments": {"value": 4}}
            and used["effect"] is not None and not _successful(items, "beichen_tools_register_candidate")
            and not _successful(items, "sequence_authoring_publish_candidate"), "standalone_exact_owner_or_durable_effect_missing")
        result = used["result"].output
        check(result == {"value": 8} if kind == "skill" else result.get("mcp_is_error") is False and result.get("mcp_structured") == {"value": 8},
            "actual_standalone_material_behavior_missing")
        facts.update(owner_ref=ref, owner_version=used["request"].arguments["owner_version"], actual_value=8,
            mature_tool_or_ability_registered=False, original_effect_receipt_sha256=sha(used["effect"].model_dump(mode="json")),
            direct_official_mcp_sdk_result=kind == "mcp", direct_original_child_model_owner=kind == "skill")
    elif stage in {"skill_cleanup", "mcp_cleanup"}:
        kind = "skill" if stage == "skill_cleanup" else "mcp"
        key = "skill_id" if kind == "skill" else "server_id"
        saved = _one(items, "sequence_authoring_put_" + kind, lambda item:
            item["request"].arguments.get(key) == ids[key] and item["request"].arguments.get("enabled") is False)
        enabled, material_sha = _managed_material(owner, kind)
        check(enabled is False and material_sha == _case["managed_versions"][kind], "standalone_cleanup_replaced_material")
        facts.update(test_registration_disabled_only=True, original_source_and_contract_preserved=True,
            manual_connector_confirmation_required=kind == "mcp", original_author_receipt_sha256=sha(saved["result"].output))
    elif stage == "materials_import_export":
        expected, files = _passive_material()
        imported = _one(items, "sequence_authoring_materials_import", lambda item: item["request"].arguments == expected)
        snapshot = imported["result"].output["snapshot_id"]
        check(imported["result"].output.get("execution_trust") is False and imported["result"].output.get("registered") is False, "passive_import_fabricated_trust")
        exported = _one(items, "sequence_authoring_materials_export", lambda item: item["request"].arguments.get("snapshot_id") == snapshot)
        facts = _archive(owner, run_id, exported, expected_files=files, expected_snapshot=snapshot)
        facts.update(passive_test_vector_not_model_authored_code=True, binary_test_contains_all_256_byte_values=True)
    elif stage == "alarm_dispatch":
        alarm = _one(items, "android_phone_alarm_set")
        dispatched = alarm["result"].output
        check(dispatched.get("operation") == "set_alarm" and dispatched.get("request_status") == "request_dispatched"
            and dispatched.get("alarm_saved_verified") is False and dispatched.get("ringing_verified") is False,
            "original_clock_dispatch_receipt_missing")
        check(dispatched.get("hour") == _case["payload"]["alarm_hour"]
            and dispatched.get("minute") == _case["payload"]["alarm_minute"]
            and dispatched.get("weekdays") == [] and dispatched.get("repeat_mode") == "once_next_occurrence"
            and dispatched.get("label") == "Maintenance " + _case["token"][:8], "original_alarm_target_changed")
        facts.update(original_phone_alarm_execution_id=str(alarm["request"].execution_id), request_dispatched=True,
            alarm_saved_verified=False, ringing_verified=False, human_clock_foreground_review_required=True,
            original_alarm_receipt_sha256=sha(alarm["result"].output))
    else:
        check(False, "unknown_author_stage")
    facts.update(_preserved(owner))
    report = {"stage": stage, "run_id": run_id, "facts": facts, "original_tool_journal": _safe_journal(items),
        "failed_or_denied_call_count": sum(item["result"].status.value != "succeeded" for item in items),
        "original_context_usage": _usage_context(owner, run_id), "model_action_admitted_through_original_run": True,
        "observer_invoked_authoring_or_execution_api": False, "unknown_effects_replayed": False}
    _case["reports"].append(report)
    _case.update(index=_case["index"] + 1, pending=None, pending_run_id=None)
    return report


def _bound_run(owner, payload):
    check(set(payload) == {"stage", "run_id"} and payload["stage"] == _case.get("pending")
        and _case.get("pending_run_id") is None, "author_stage_run_already_bound_or_changed")
    record = owner.formal_host.trusted_run(payload["run_id"], read_only=True)
    check(record.root_event.session.session_id in _base["_state"]["sessions"], "author_run_not_test_owned")
    _case["pending_run_id"] = payload["run_id"]
    return {"run_id": payload["run_id"], "stage": payload["stage"], "original_test_session_binding": True}


def _inspect_retained_material(owner, payload):
    from core.beichen_hub.contracts import MessagePayload, TextContentPart
    check(not _case and set(payload) == {"original_token", "run_id"}, "retained_material_inputs_invalid")
    token, run = payload["original_token"], payload["run_id"]
    check(str(uuid.UUID(token)) == token and isinstance(run, str) and re.fullmatch(r"run_[a-f0-9]{32}", run),
        "retained_material_identifiers_invalid")
    record = owner.formal_host.trusted_run(run, read_only=True)
    check(record.state.status.value == "completed", "retained_material_run_not_completed")
    _case.update(token=token, ids=_author_ids(token), payload={}, owner_refs={})
    root = record.root_event.payload
    check(isinstance(root, MessagePayload) and len(root.content) == 1 and isinstance(root.content[0], TextContentPart)
        and root.content[0].text == _prompt("materials_import_export"), "retained_material_original_objective_changed")
    session = record.root_event.session.session_id
    ui = json.loads(_ui.readMaintenanceOwnedSessionReceipt(session, token))
    check(ui.get("test_label_matches") is True and ui.get("hidden") is False and ui.get("message_count", 0) > 0,
        "retained_material_original_session_changed")
    _base["_state"].setdefault("sessions", set()).add(session)
    items = _journal(owner, run)
    _case["retained_inspection_safe_journal"] = _safe_journal(items)
    _check_requested_tools(owner, items, "materials_import_export")
    expected, files = _passive_material()
    imported = _one(items, "sequence_authoring_materials_import", lambda item: item["request"].arguments == expected)
    check(imported["result"].output.get("execution_trust") is False and imported["result"].output.get("registered") is False,
        "passive_import_fabricated_trust")
    snapshot = imported["result"].output["snapshot_id"]
    exported = _one(items, "sequence_authoring_materials_export", lambda item: item["request"].arguments.get("snapshot_id") == snapshot)
    return {"run_id": run, "passed": True, "readonly_retained_run_verification": True,
        "model_or_effect_replayed": False, "new_paid_requests": 0, "pre_run_preservation_claimed": False,
        "facts": _archive(owner, run, exported, expected_files=files, expected_snapshot=snapshot),
        "original_tool_journal": _safe_journal(items)}


def _pending_observation(owner):
    run_id = _case.get("pending_run_id")
    if run_id is None:
        return None
    record = owner.formal_host.trusted_run(run_id, read_only=True)
    check(record.root_event.session.session_id in _base["_state"]["sessions"], "author_run_not_test_owned")
    state = owner.app.runtime.get_run(run_id)
    result = {"run_id": run_id, "status": state.status.value,
        "phase": state.phase.value if state.phase is not None else None, "unknown_effects_replayed": False}
    code = state.failure_code
    if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code):
        result["original_failure_code"] = code
    try:
        result["original_tool_journal"] = _safe_journal(_journal(owner, run_id))
    except _base["ProbeError"] as error:
        result["unsettled_or_unavailable_journal_code"] = error.code
    return result


def _dispatch(bridge, operation, payload):
    if operation == "inspect_retained_material":
        return _inspect_retained_material(_owner(bridge), payload)
    if operation == "begin":
        return _begin(bridge, payload)
    if operation == "resume":
        return _resume(bridge, payload)
    if operation == "plan":
        return _plan(bridge)
    if operation == "bind_run":
        return _bound_run(_owner(bridge), payload)
    if operation == "verify":
        return _verify(bridge, payload)
    if operation == "status":
        owner = _owner(bridge)
        return {"profile": _case.get("profile"), "pending_stage": _case.get("pending"), "reports": _case.get("reports", []),
            "pending_original_observation": _pending_observation(owner),
            "actual_provider_usage": _base["_state"]["observer"].snapshot(), "unknown_effects_replayed": False}
    if operation == "finish":
        owner = _owner(bridge)
        check(_case["pending"] is None and _case["index"] == len(_case["steps"]), "author_stage_or_cleanup_pending_no_replay")
        return {"profile": _case["profile"], "completed_stages": _case["steps"], "reports": _case["reports"],
            "preservation": _preserved(owner), "actual_provider_usage": _base["_state"]["observer"].snapshot(),
            "audit_and_source_retained": True, "paid_cost_inferred": False}
    check(False, "unknown_author_probe_operation")


def probe_json(operation, raw="{}"):
    try:
        check(isinstance(raw, str) and len(raw.encode("utf-8")) <= MAX_PAYLOAD_BYTES, "author_probe_input_budget_exceeded")
        payload = json.loads(raw)
        check(isinstance(payload, dict), "author_probe_inputs_invalid")
        import android_bridge as bridge
        with bridge._require_identity().authenticated_operation():
            result = _dispatch(bridge, operation, payload)
        return _base["canonical"]({"ok": True, **result})
    except Exception as error:
        code = getattr(error, "code", "registered.maintenance.author_probe_failed")
        if not isinstance(code, str) or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,160}", code) is None:
            code = "registered.maintenance.author_probe_failed"
        positions = []
        frame = error.__traceback__
        while frame is not None and len(positions) < 12:
            filename = frame.tb_frame.f_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
            name = frame.tb_frame.f_code.co_name
            positions.append({"file": filename if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", filename) else "python",
                "function": name if re.fullmatch(r"[A-Za-z0-9_<>]{1,100}", name) else "python", "line": frame.tb_lineno})
            frame = frame.tb_next
        return json.dumps({"ok": False, "error_code": code, "error_type": type(error).__name__,
            "failure_code_positions": positions, "frame_locals_recorded": False, "exception_message_recorded": False,
            "original_tool_journal": _case.get("retained_inspection_safe_journal") if operation == "inspect_retained_material" else None})
