"""Cold-only cancellation of a claim that never entered the original queue."""
import json

from mobile_cold_start import ABANDONED_REASON, require_cold_start_permit
from xingshi_contracts import XingshiIntegrityError


_EFFECT_TABLES = (
    ("formal_steps", "run_id"), ("formal_barriers", "run_id"),
    ("formal_source_bindings", "run_id"), ("formal_run_input_manifests", "run_id"),
    ("formal_run_input_manifest_members", "run_id"),
    ("formal_run_input_consumptions", "run_id"), ("formal_run_source_activations", "run_id"),
    ("formal_staged_commit_payloads", "run_id"), ("commit_receipts", "run_id"),
    ("run_receipts", "run_id"), ("xingshi_formal_executions", "formal_run_id"),
    ("xingshi_formal_candidates", "formal_run_id"),
)


def cancel_unqueued_cold_claim(host, business, run_id, *, startup):
    scope = host.scope
    require_cold_start_permit(startup, scope, business.database)
    with business._transaction(scope, "cold_start_record") as db:
        require_cold_start_permit(startup, scope, business.database)
        run = business._run(db, scope, run_id)
        if (run["status"] != "pending" or run.get("source_manifest_sha256") is not None
                or run.get("source_fingerprint_sha256") is not None
                or run["trigger_kind"] not in {"manual", "scheduled"}
                or db.execute("SELECT 1 FROM xingshi_job_queue WHERE job_id=?", (run["job_id"],)).fetchone()):
            raise XingshiIntegrityError("mobile.restart.unqueued_claim_not_pristine")
        for table, column in _EFFECT_TABLES:
            if db.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (run_id,)).fetchone():
                raise XingshiIntegrityError("mobile.restart.unqueued_claim_has_effects")
        now = host.now()
        if now < run["updated_at_unix_ms"]:
            raise XingshiIntegrityError("mobile.restart.unqueued_claim_clock_changed")
        db.execute("""CREATE TABLE IF NOT EXISTS mobile_cold_start_unqueued_claim_audit (
            run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, job_id TEXT NOT NULL,
            original_revision INTEGER NOT NULL, stopped_revision INTEGER NOT NULL,
            original_record_json TEXT NOT NULL CHECK(json_valid(original_record_json)),
            reason_code TEXT NOT NULL, unknown_effects INTEGER NOT NULL CHECK(unknown_effects=1),
            cancelled_at_unix_ms INTEGER NOT NULL)""")
        original = json.dumps(run, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        previous = run["revision"]
        business._touch_run(db, run, now, status="cancelled", error_code=ABANDONED_REASON)
        db.execute("INSERT INTO mobile_cold_start_unqueued_claim_audit VALUES(?,?,?,?,?,?,?,1,?)",
            (run_id, scope.workspace_id, run["job_id"], previous, run["revision"], original, ABANDONED_REASON, now))
        require_cold_start_permit(startup, scope, business.database)


def verified_unqueued_cold_cancel(business, scope, run):
    with business._transaction(scope, "cold_start_read", write=False) as db:
        return _verified_unqueued_cold_cancel(db, scope, run)


def _verified_unqueued_cold_cancel(db, scope, run):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_cold_start_unqueued_claim_audit'").fetchone() is None:
        return False
    audit = db.execute("SELECT * FROM mobile_cold_start_unqueued_claim_audit WHERE run_id=? AND workspace_id=?",
        (run["run_id"], scope.workspace_id)).fetchone()
    if audit is None:
        return False
    original = json.loads(audit["original_record_json"])
    return (run["status"] == "cancelled" and run.get("error_code") == ABANDONED_REASON
        and audit["reason_code"] == ABANDONED_REASON and audit["unknown_effects"] == 1
        and audit["job_id"] == run["job_id"] == original.get("job_id")
        and original.get("run_id") == run["run_id"] and original.get("workspace_id") == scope.workspace_id
        and original.get("status") == "pending" and original.get("revision") == audit["original_revision"]
        and audit["stopped_revision"] == run["revision"] == audit["original_revision"] + 1)
