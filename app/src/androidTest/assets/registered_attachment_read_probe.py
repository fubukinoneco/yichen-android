"""Passive test-only original B6 Run/tool/ACK audit. No file import or submission."""
import json
import re

from registered_storage_selection_probe import local_document_descriptions


def _check(value, code):
    if not value:
        raise ValueError("attachments_acceptance." + code)


def inspect_attachment_run(bridge, registered, session, raw):
    state = registered["_state"]
    _check(state.get("attachments_enabled") is True, "guard_required")
    value = json.loads(raw)
    _check(set(value) == {"run_id", "manifest", "picked"}, "request_invalid")
    run_id, manifest, picked = value["run_id"], value["manifest"], value["picked"]
    _check(session in state["sessions"] and run_id in state["runs"], "registered_run_required")
    _check(manifest["scope"] == "TEST_ONLY_registered_B6_synthetic_attachments"
           and manifest["token"] == state["token"].replace("-", "")
           and manifest["destination"] == "b6-" + manifest["token"] and manifest["zip_member"] == "payload.txt",
           "fixture_scope_invalid")
    _check(len(picked) == len(manifest["entries"]) == 3, "three_original_copies_required")
    entries = {item["role"]: item for item in manifest["entries"]}
    _check(set(entries) == {"txt", "zip", "control"}, "fixture_roles_invalid")
    owner = bridge._owner
    _check(owner is not None, "original_owner_missing")
    proof = registered["_run"](bridge, session, run_id)
    _check(proof["run_status"] == "completed" and proof["final_count"] == proof["ui_receipt_count"] == 1
           and proof["final_acked"] and proof["final_preview_matches"], "original_final_ack_incomplete")
    record = owner.app.runtime_state.run_repository.get(run_id)
    descriptions = local_document_descriptions(record)
    _check(len(descriptions) == 3 and all(part.kind != "attachment" for part in record.root_event.payload.content),
           "descriptions_only_required")
    paths = {}
    for role, entry in entries.items():
        matches = [item for item in picked if item["filename"] == entry["filename"]]
        _check(len(matches) == 1, "picker_filename_mismatch")
        item = matches[0]
        token = item["token"]
        _check(re.fullmatch(r"[0-9a-f]{32}", token) is not None, "picker_token_invalid")
        description = descriptions.get(token)
        _check(description is not None and description["filename"] == entry["filename"]
               and description["path"] == "uploads/" + item["name"]
               and description["size_bytes"] == item["size_bytes"] == entry["size_bytes"]
               and description["sha256"] == item["sha256"] == entry["sha256"]
               and description["media_type"] == "file", "original_description_mismatch")
        paths[role] = description["path"]
    # Expected codes are private synthetic fixture expectations, never user prompt text.
    inbound = json.dumps(record.root_event.payload.model_dump(mode="json"), ensure_ascii=True)
    _check(all(code not in inbound for code in manifest["expected_codes"].values()), "file_body_in_inbound")
    registered["_workbench_fixture_state"](bridge, owner.formal_host)
    with registered["_readonly"](state["runtime_db"]) as db:
        rows = db.execute("SELECT tool_call_id FROM tool_executions WHERE run_id=? AND result_payload IS NOT NULL",
                          (run_id,)).fetchall()
    results = [owner.app.runtime_state.tool_executions.lookup_by_identity(run_id, row[0]) for row in rows]
    results = [result for result in results if result is not None and result.status.value == "succeeded"]
    reads = [result.output for result in results if result.llm_name == "android_documents_read_text"
             and result.capability_id == "beichen.android.documents.read_text" and isinstance(result.output, dict)]
    for role in ("txt", "control", "zip"):
        path = paths[role] if role != "zip" else manifest["destination"] + "/payload.txt"
        text = manifest["expected_texts"][role]
        _check(any(output.get("path") == path and output.get("text") == text
                   and output.get("size_bytes") == len(text.encode("utf-8")) for output in reads),
               "original_" + role + "_read_missing")
    extracts = [result.output for result in results if result.llm_name == "android_documents_extract_zip"
                and result.capability_id == "beichen.android.documents.extract_zip" and isinstance(result.output, dict)
                and result.output.get("path") == paths["zip"]]
    _check(len(extracts) == 1, "original_extract_missing_or_repeated")
    extracted = extracts[0]
    _check(extracted.get("target_directory") == manifest["destination"] and extracted.get("created") is True
           and extracted.get("file_count") == extracted.get("entry_count") == 1
           and extracted.get("directory_count") == 0 and extracted.get("contents_included") is False
           and extracted.get("expanded_size_bytes") == len(manifest["expected_texts"]["zip"].encode("utf-8")),
           "original_extract_result_mismatch")
    final = [item for item in owner.app.runtime.inspect_run_responses(run_id)
             if item.response is not None and item.response.kind.value == "final"]
    text = "\n".join(getattr(part, "text", "") for item in final for part in item.response.items)
    _check(all(text.count(code) == 1 for code in manifest["expected_codes"].values()), "final_result_mismatch")
    return {"verified": True, "original_run_verified": True, "descriptor_only_inbound": True,
            "original_txt_read_verified": True, "original_zip_extract_and_read_verified": True,
            "original_control_read_verified": True, "fixture_count": 3, "original_final_count": 1,
            "original_unique_ui_ack_verified": True, "extra_run_submitted": False,
            "workbench_used": False, "file_contents_in_report": False}
