"""Test-only, no-model explanation of one historical UI progress append.

The original batch remains failed: its lost pre-run preservation snapshot is
not reconstructed. User text is compared in memory and never returned.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import runpy
import zlib

from mobile_activity import MobileActivityReader


BATCH_ID = "d9a24f1b-3a79-4cd8-a1b2-ace0b9d77ec8"
OLD_SESSION = "android-local-104"
NEW_SESSION = "android-local-105"
SOURCE_RUN = "run_b64cd96c9f694b129481ff97368c1c75"
NEW_RUNS = ("run_6ec2094007684ff9bbdb839de76882d1", "run_3f2f38f16c574a29b89294fcf70a5740")
OLD_ROW, NEW_USER_ROW = 3426, 3425
_TERMINAL = {"completed", "failed", "cancelled", "timed_out"}


class ProbeError(Exception):
    pass


def _check(value, code):
    if not value:
        raise ProbeError("conversation_preservation." + code)


@contextmanager
def deny_http():
    """Reject requests from existing and new sync/async physical HTTP clients."""
    import httpx
    sync, asynchronous = httpx.Client.send, httpx.AsyncClient.send
    rejected = []

    def reject(*args, **kwargs):
        rejected.append(True)
        raise ProbeError("conversation_preservation.http_forbidden")

    async def reject_async(*args, **kwargs):
        reject()

    httpx.Client.send, httpx.AsyncClient.send = reject, reject_async
    try:
        yield rejected
    finally:
        httpx.Client.send, httpx.AsyncClient.send = sync, asynchronous


def verify_trace(repository, ui):
    """Original typed decode and original mobile projection, not a lost baseline."""
    message = ui["message"]
    _check(message["row_id"] == OLD_ROW and message["session_id"] == OLD_SESSION
           and message["role"] == "SYSTEM" and message["source_run_id"] == SOURCE_RUN
           and message["progress_phase"] == "budget" and message["progress_status"] == "notice"
           and isinstance(message["text"], str) and message["text"], "original_progress_row_mismatch")
    _check(ui["activity_session"] == OLD_SESSION and isinstance(ui["activity_cursor"], str)
           and ui["activity_cursor"].isascii() and ui["activity_cursor"].isdigit(), "activity_target_or_cursor_missing")
    cursor = int(ui["activity_cursor"])
    rows = repository._database.read_all("SELECT * FROM trace_records WHERE run_id=? "
        "AND category='runtime_event' AND name='agent.context_budget' ORDER BY row_number LIMIT 129", (SOURCE_RUN,))
    _check(0 < len(rows) <= 128, "budget_trace_inventory_invalid")
    matches = []
    for row in rows:
        record = repository._decode_row(row)
        verify_payload_bytes(repository, row, record)
        _check(str(record.run_id) == SOURCE_RUN and record.category.value == "runtime_event"
               and record.name == "agent.context_budget", "decoded_trace_scope_mismatch")
        position = int(row["row_number"])
        page = MobileActivityReader(repository).page(SOURCE_RUN, OLD_SESSION, position - 1)
        projected = [entry for entry in page["items"]
                     if entry.get("event_id") == str(record.trace_record_id) and entry["position"] == position]
        if len(projected) != 1:
            continue
        item = projected[0]["item"]
        if (item == {"kind": "status", "phase": "budget", "status": "notice", "text": message["text"]}
                and ui["trace_receipts"].get("trace:" + str(record.trace_record_id)) == OLD_SESSION
                and cursor >= position):
            matches.append((str(record.trace_record_id), position))
    _check(len(matches) == 1, "exact_original_budget_receipt_cursor_unproven")
    event_id, position = matches[0]
    return {"original_budget_text_equal": True, "original_trace_decoded": True,
            "trace_payload_bytes_hash_verified": True,
            "original_activity_projection_equal": True, "trace_receipt_original_target": True,
            "activity_cursor_covers_trace": True, "source_run_id": SOURCE_RUN,
            "session_id": OLD_SESSION, "ui_row_id": OLD_ROW, "trace_event_id": event_id,
            "trace_position": position}


def verify_payload_bytes(repository, row, record):
    # The original decoder does not check its sha256 argument. Verify this
    # audit's source bytes locally, and cross-check the original encoder.
    stored = bytes(row["payload"])
    if row["payload_codec"] == "json":
        raw = stored
    elif row["payload_codec"] == "json+zlib":
        raw = zlib.decompress(stored)
    else:
        raise ProbeError("conversation_preservation.original_payload_codec_invalid")
    canonical = repository._codec.encode(record.payload)
    _check(hashlib.sha256(raw).hexdigest() == row["payload_sha256"] == canonical.sha256
           and len(raw) == row["payload_bytes"] == canonical.uncompressed_bytes,
           "original_payload_bytes_hash_mismatch")


def _run_scope(record, host, session, *, runs=None, gateway=None, expected_owner=None):
    from core.beichen_hub.contracts import canonical_json_hash

    _check(record is not None and record.root_event.session.session_id == session
           and record.root_event.source.adapter == "native_frontend"
           and record.root_event.source.instance_id == "native-default", "original_run_target_mismatch")
    actual = record.root_event.source.metadata.get("beichen_trusted_host_scope")
    expected = host.governance.trusted_host_scope(session)
    generation = actual.get("desktop_worker_generation") if isinstance(actual, dict) else None
    _check(type(generation) is int and 0 < generation <= expected["desktop_worker_generation"]
           and actual == {**expected, "desktop_worker_generation": generation}, "original_run_scope_mismatch")
    target = record.root_event.reply_target
    if target is not None:
        _check(target.address.get("session_id") == session, "original_run_target_mismatch")
        return
    # Original internal task feedback deliberately has no reply target. Its
    # exact registered event/binding must prove the real owner target instead.
    _check(runs is not None and gateway is not None, "callback_owner_binding_unavailable")
    owner_id = gateway.registered_feedback_owner(str(record.state.run_id), record)
    _check(owner_id and owner_id != str(record.state.run_id)
           and (expected_owner is None or owner_id == expected_owner), "callback_owner_binding_invalid")
    owner = runs.get(owner_id)
    _check(owner is not None and owner.root_event.reply_target is not None, "callback_owner_target_unavailable")
    _run_scope(owner, host, session)
    row = gateway._store.get(record.root_event.metadata["task_id"])
    _check(row is not None and row["acknowledged"] == 1, "callback_original_report_not_acked")
    binding = json.loads(row["binding_json"])
    _check(binding["session_id"] == session and binding["request"]["owner_run_id"] == owner_id
           and binding["owner_event_sha256"] == canonical_json_hash(owner.root_event.model_dump(mode="json")),
           "callback_original_owner_hash_mismatch")


def probe_json(ui_json):
    stage = "parse"
    try:
        import android_bridge as bridge
        ui = json.loads(ui_json)
        with bridge._lock, deny_http() as rejected:
            stage = "identity"
            identity = bridge._require_identity()
            with identity.authenticated_operation() as snapshot:
                stage = "owner"
                _check(bridge._owner is not None, "owner_not_open")
                owner = bridge._require_owner()
                host = owner.formal_host
                _check(owner.app is not None and bridge._formal_host is host and host.identity is identity,
                       "original_application_unavailable")
                host.governance.authorize(host.scope, action="formal_memory.read")
                stage = "ui_scope"
                _check(ui["source"] == "original_ConversationStore"
                       and Path(ui["database_path"]).resolve() ==
                       (Path(snapshot["identity_directory"]) / "ui" / "conversations.sqlite3").resolve(),
                       "original_ui_database_scope_mismatch")
                _check(ui["first_new_user"] == {"row_id": NEW_USER_ROW, "session_id": NEW_SESSION, "role": "USER"}
                       and ui["old_append_row_ids"] == [OLD_ROW] and ui["new_runs_in_old_sessions"] == [],
                       "registered_append_inventory_mismatch")
                stage = "runtime_inventory"
                runs = owner.app.runtime_state.run_repository
                before = runs.status_counts()
                _check(all(not count for status, count in before.items() if status not in _TERMINAL),
                       "runtime_not_quiescent")
                before_ids = tuple(row["run_id"] for row in runs._database.read_all("SELECT run_id FROM runs ORDER BY run_id"))
                stage = "run_scope"
                _run_scope(runs.get(SOURCE_RUN), host, OLD_SESSION, runs=runs, gateway=owner.workbench_gateway)
                for run_id in NEW_RUNS:
                    _run_scope(runs.get(run_id), host, NEW_SESSION, runs=runs, gateway=owner.workbench_gateway,
                        expected_owner=NEW_RUNS[0] if run_id == NEW_RUNS[1] else None)
                stage = "original_trace"
                result = verify_trace(owner.app.xingshi_graph.trace_repository, ui)
                stage = "final_fence"
                _check(runs.status_counts() == before and before_ids == tuple(row["run_id"]
                       for row in runs._database.read_all("SELECT run_id FROM runs ORDER BY run_id")),
                       "runtime_inventory_changed")
                _check(bridge._owner is owner and owner.formal_host is host and not rejected,
                       "original_owner_or_transport_changed")
        return json.dumps({"ok": True, **result, "batch_id": BATCH_ID,
            "new_owner_run_id": NEW_RUNS[0], "new_callback_run_id": NEW_RUNS[1],
            "new_runs_absent_from_old_sessions": True, "only_observed_old_append_is_progress": True,
            "runtime_runs_unchanged": True, "all_http_rejected": True, "no_http_attempts": True,
            "lost_baseline_restored": False, "original_batch_passed": False}, ensure_ascii=True, allow_nan=False)
    except Exception as error:
        code = error.args[0] if isinstance(error, ProbeError) else "conversation_preservation.original_read_failed"
        return json.dumps({"ok": False, "error_code": code, "error_stage": stage}, ensure_ascii=True, allow_nan=False)


def fixture_digest_json(path, sessions_json):
    """Reuse the old strict gate only on this helper's isolated synthetic UI DB."""
    try:
        database = Path(path).resolve()
        allowed = Path(__file__).resolve().parent / "isolated-conversations"
        _check(database.is_relative_to(allowed) and database.name == "conversations.sqlite3",
               "fixture_database_scope_mismatch")
        sessions = json.loads(sessions_json)
        _check(isinstance(sessions, list) and sessions and all(isinstance(value, str) for value in sessions),
               "fixture_sessions_invalid")
        with deny_http() as rejected:
            original = runpy.run_path(str(Path(__file__).with_name("registered_install_probe.py")))
            ids, digest = original["_ui_digest"](database, sessions)
            _check(ids == sessions and not rejected, "fixture_digest_sessions_or_transport_changed")
        return json.dumps({"ok": True, "digest": digest}, ensure_ascii=True, allow_nan=False)
    except Exception as error:
        code = error.args[0] if isinstance(error, ProbeError) else "conversation_preservation.fixture_digest_failed"
        return json.dumps({"ok": False, "error_code": code}, ensure_ascii=True, allow_nan=False)
