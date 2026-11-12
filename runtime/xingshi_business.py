"""Authenticated SQLite port of formal Xingshi business transactions.

Model execution and artifact creation remain with the original formal host.
This owner freezes sources, fences proposals, and atomically publishes typed
business rows with their final receipt. No model or notebook call occurs in a
SQLite transaction.
"""
from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from core.beichen_hub.xingshi_graph import formal_analysis as original
from xingshi_business_contracts import (
    BUSINESS_STEP, COMMIT_STEP, DAILY_KINDS, DATASETS, MODEL_KINDS, SUCCESS, TERMINAL,
    dto, identifier, normalize_selection, period_window, proposal, sha_parts, validate_proposal,
    validate_reading_view, validate_internal_reading_fragments,
)
from xingshi_business_schema import DDL
from xingshi_business_mutations import FormalBusinessMutations
from xingshi_business_queries import FormalBusinessQueries
from xingshi_contracts import (
    ExactIntegerCanonicalJson, XingshiAccessDenied, XingshiIntegrityError,
    XingshiInvalidRequest, XingshiLeaseConflict, XingshiSourceConflict,
    canonical_bytes, canonical_hash, checked_hash, checked_int,
)
from xingshi_jobs import XingshiJobQueue
from xingshi_projection import model_visible


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class XingshiBusinessStore(FormalBusinessMutations, FormalBusinessQueries):
    def __init__(self, database, memory_store, *, access_port, canonical_port=None,
                 job_queue=None, semantic_search=None) -> None:
        if memory_store.database is not database:
            raise XingshiIntegrityError("xingshi.formal.database_owner_mismatch")
        self.database = database
        self.memory_store = memory_store
        self._access = access_port
        self._canonical = canonical_port or ExactIntegerCanonicalJson()
        self._semantic_search = semantic_search
        self._verification = threading.local()
        self.jobs = job_queue or XingshiJobQueue(database, access_port=access_port)
        if self.jobs.database is not database:
            raise XingshiIntegrityError("xingshi.formal.database_owner_mismatch")
        # Earlier experimental schemas conflated raw integrity and P0 hashes.
        # They are rejected rather than silently rewriting durable bindings.
        database.initialize_schema("xingshi.formal.business", 3, DDL)
        from mobile_business_mutation_receipts import COMPONENT, DDL as RECEIPT_DDL, VERSION
        database.initialize_schema(COMPONENT, VERSION, RECEIPT_DDL)
        from mobile_business_contract_migration import migrate_business_contract_rows
        with database.transaction() as connection:
            migrate_business_contract_rows(connection)

    def _hash(self, value):
        return canonical_hash(value, self._canonical)

    def _authorize(self, scope, action):
        scope.validate()
        if self._access is None:
            raise XingshiAccessDenied()
        self._access.authorize(scope, action="xingshi.formal." + action)

    @contextmanager
    def _transaction(self, scope, action, *, write=True):
        guard = getattr(self._access, "authenticated_operation", None)
        with guard() if guard is not None else nullcontext():
            self._authorize(scope, action)
            with self.database.transaction(write=write) as db:
                self.memory_store._binding(db, scope)
                previous = getattr(self._verification, "transaction", None)
                previous_context = getattr(self._verification, "context", None)
                self._verification.transaction = set()
                self._verification.context = {"connection": db, "scope": scope,
                    "verified": self._verification.transaction, "authorities": {},
                    "epoch": (db.total_changes, db.execute("PRAGMA schema_version").fetchone()[0]),
                    "token": object()}
                try:
                    yield db
                    self._authorize(scope, action)
                    self.memory_store._binding(db, scope)
                finally:
                    self._verification.transaction = previous
                    self._verification.context = previous_context

    def _verification_context(self, db, scope):
        context = getattr(self._verification, "context", None)
        if (context is None or context["connection"] is not db or context["scope"] != scope
                or context["verified"] is not getattr(self._verification, "transaction", None)
                or not db.in_transaction):
            return None
        epoch = (db.total_changes, db.execute("PRAGMA schema_version").fetchone()[0])
        if epoch != context["epoch"]:
            context["verified"].clear()
            context["authorities"].clear()
            context["epoch"] = epoch
        return context

    def _run(self, db, scope, run_id):
        identifier(run_id)
        row = db.execute("SELECT * FROM formal_runs WHERE run_id=? AND workspace_id=?",
                         (run_id, scope.workspace_id)).fetchone()
        if row is None:
            raise XingshiSourceConflict("xingshi.formal.run_not_found")
        value = json.loads(row["record_json"])
        for key in ("run_id", "workspace_id", "job_id", "task_kind", "period_key", "generation", "status", "revision"):
            if value.get(key) != row[key]:
                raise XingshiIntegrityError("xingshi.formal.run_index_mismatch")
        return value

    def _save_run(self, db, value, expected_revision=None):
        indexed = tuple(value[key] for key in ("run_id", "workspace_id", "job_id", "task_kind", "period_key", "generation", "status", "revision"))
        if expected_revision is None:
            db.execute("INSERT INTO formal_runs VALUES (?,?,?,?,?,?,?,?,?)", (*indexed, _json(value)))
        else:
            changed = db.execute("UPDATE formal_runs SET status=?,revision=?,record_json=? WHERE run_id=? AND revision=?",
                                 (value["status"], value["revision"], _json(value), value["run_id"], expected_revision)).rowcount
            if changed != 1:
                raise XingshiSourceConflict("xingshi.formal.run_revision_conflict")

    def _touch_run(self, db, run, now, **changes):
        previous = run["revision"]
        run.update(changes)
        run["revision"] = previous + 1
        run["updated_at_unix_ms"] = max(now, run["updated_at_unix_ms"])
        self._save_run(db, run, previous)

    def _eligible(self, db, scope, run):
        head = db.execute("SELECT head_run_id,head_generation FROM formal_period_heads WHERE workspace_id=? AND task_kind=? AND period_key=?",
                          (scope.workspace_id, run["task_kind"], run["period_key"])).fetchone()
        if head is None:
            raise XingshiIntegrityError("xingshi.formal.period_head_missing")
        if head[0] == run["run_id"] and head[1] == run["generation"]:
            return
        if (run.get("supersedes_run_id") == head[0] and run["generation"] > head[1]
                and self._run(db, scope, head[0])["status"] in TERMINAL):
            newer = db.execute("SELECT 1 FROM formal_runs WHERE workspace_id=? AND task_kind=? AND period_key=? AND generation>? AND status NOT IN ('failed','blocked','cancelled') LIMIT 1",
                               (scope.workspace_id, run["task_kind"], run["period_key"], run["generation"])).fetchone()
            if newer is None:
                return
        raise XingshiSourceConflict("xingshi.formal.period_head_changed")

    def _fence(self, db, scope, run, fence, now, *, allow_retry=False):
        if run["status"] in SUCCESS | {"cancelled"} or (run["status"] in {"failed", "blocked"} and not allow_retry):
            raise XingshiSourceConflict("xingshi.formal.run_terminal")
        self._eligible(db, scope, run)
        job = self.jobs.assert_fence(db, scope, fence, now)
        if (job["job_id"] != run["job_id"] or job["workspace_id"] != scope.workspace_id
                or job["job_type"] != "xingshi.formal." + run["task_kind"]):
            raise XingshiLeaseConflict("xingshi.formal.execution_fence_mismatch")
        return job

    def get_run(self, scope, run_id):
        with self._transaction(scope, "read", write=False) as db:
            return self._run(db, scope, run_id)

    def list_runs(self, scope, *, task_kind=None, limit=100):
        checked_int(limit, minimum=1, maximum=100)
        if task_kind is not None and task_kind not in (*MODEL_KINDS, "monthly_backup"):
            raise XingshiInvalidRequest()
        with self._transaction(scope, "read", write=False) as db:
            rows = db.execute("SELECT run_id FROM formal_runs WHERE workspace_id=? AND (? IS NULL OR task_kind=?) ORDER BY rowid DESC LIMIT ?",
                              (scope.workspace_id, task_kind, task_kind, limit)).fetchall()
            return [self._run(db, scope, row[0]) for row in rows]

    def claim_period(self, scope, request):
        required = {"run_id", "job_id", "workspace_id", "task_kind", "period_key", "trigger_kind", "timezone_name", "window_start_unix_ms", "window_end_exclusive_unix_ms", "graph_id", "graph_hash", "binding_version", "prompt_bundle_hash", "output_contract_version", "route", "now_unix_ms"}
        optional = {"source_selection", "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256"}
        if not isinstance(request, dict) or not required <= set(request) or set(request) - required - optional:
            raise XingshiInvalidRequest("xingshi.formal.invalid_claim")
        request = copy.deepcopy(request)
        for key in ("run_id", "job_id", "workspace_id", "graph_id"):
            identifier(request[key])
        for key in ("graph_hash", "prompt_bundle_hash"):
            checked_hash(request[key])
        for key in ("binding_version", "output_contract_version", "now_unix_ms"):
            checked_int(request[key], minimum=1)
        kind = request["task_kind"]
        if kind not in (*MODEL_KINDS, "monthly_backup") or request["trigger_kind"] not in ("scheduled", "manual", "recovery_repair") or request["workspace_id"] != scope.workspace_id:
            raise XingshiInvalidRequest("xingshi.formal.invalid_claim")
        if (request["window_start_unix_ms"], request["window_end_exclusive_unix_ms"]) != period_window(kind, request["period_key"], request["timezone_name"]):
            raise XingshiInvalidRequest("xingshi.formal.period_window_mismatch")
        route = request["route"]
        if not isinstance(route, dict) or set(route) != {"channel_id", "model_id", "generation"}:
            raise XingshiInvalidRequest("xingshi.formal.invalid_route")
        identifier(route["channel_id"])
        identifier(route["model_id"])
        checked_int(route["generation"], minimum=1)
        selection, _, _ = normalize_selection(request.get("source_selection"), request)
        if selection is not None and (request["trigger_kind"] != "manual" or kind == "monthly_backup"):
            raise XingshiInvalidRequest("xingshi.formal.invalid_source_selection")
        supplied_super, super_kind = request.get("supersedes_run_id"), request.get("supersession_kind")
        fingerprint = request.get("source_fingerprint_sha256")
        if supplied_super is not None:
            identifier(supplied_super)
        if fingerprint is not None:
            checked_hash(fingerprint)
        if (supplied_super is None) != (super_kind is None) or (super_kind is not None and super_kind not in ("cancelled_rerun", "manual_rerun", "late_amendment")) or (super_kind == "late_amendment" and fingerprint is None):
            raise XingshiInvalidRequest("xingshi.formal.invalid_supersession")
        now = request.pop("now_unix_ms")
        with self._transaction(scope, "claim") as db:
            settings = db.execute("SELECT timezone_name,binding_profile_id FROM formal_settings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
            if settings is None or settings[0] != request["timezone_name"] or settings[1] != "xingshi.default.formal.v2.long_task":
                raise XingshiSourceConflict("xingshi.formal.settings_binding_changed")
            db.execute("INSERT INTO cognition_workspace_epochs VALUES (?,0,?) ON CONFLICT(workspace_id) DO NOTHING", (scope.workspace_id, now))
            head_row = db.execute("SELECT head_run_id FROM formal_period_heads WHERE workspace_id=? AND task_kind=? AND period_key=?", (scope.workspace_id, kind, request["period_key"])).fetchone()
            if head_row is None:
                restored = db.execute("SELECT run_id,generation FROM formal_runs WHERE workspace_id=? AND task_kind=? AND period_key=? ORDER BY generation DESC LIMIT 1", (scope.workspace_id, kind, request["period_key"])).fetchone()
                if restored:
                    db.execute("INSERT INTO formal_period_heads VALUES (?,?,?,?,?,1,?)", (scope.workspace_id, kind, request["period_key"], restored[0], restored[1], now))
                    head_row = (restored[0],)
            generation = 1
            if head_row is not None:
                head = self._run(db, scope, head_row[0])
                for key in ("timezone_name", "window_start_unix_ms", "window_end_exclusive_unix_ms"):
                    if head[key] != request[key]:
                        raise XingshiSourceConflict("xingshi.formal.period_binding_conflict")
                if head["status"] not in TERMINAL and head.get("source_selection") != selection:
                    raise XingshiSourceConflict("xingshi.formal.source_selection_conflict")
                inferred = super_kind
                if inferred is None:
                    if head["status"] == "cancelled" and request["trigger_kind"] == "manual":
                        inferred = "cancelled_rerun"
                    elif head["status"] in SUCCESS and (request["trigger_kind"] == "manual" or (request["trigger_kind"] == "scheduled" and head["trigger_kind"] == "manual")):
                        inferred = "manual_rerun"
                    elif head["status"] in ("blocked", "failed") and request["trigger_kind"] == "manual":
                        inferred = "manual_rerun"
                    elif head["status"] in SUCCESS | {"blocked", "failed"} and fingerprint is not None and fingerprint != head.get("source_fingerprint_sha256"):
                        inferred = "late_amendment"
                if inferred is None:
                    return head
                if supplied_super is not None and supplied_super != head["run_id"]:
                    raise XingshiSourceConflict("xingshi.formal.period_head_changed")
                allowed = {"cancelled_rerun": {"cancelled"}, "manual_rerun": SUCCESS | {"blocked", "failed"}, "late_amendment": SUCCESS | {"blocked", "failed"}}[inferred]
                if head["status"] not in allowed:
                    raise XingshiSourceConflict("xingshi.formal.invalid_supersession")
                if inferred == "late_amendment" and fingerprint == head.get("source_fingerprint_sha256"):
                    return head
                descendants = db.execute("SELECT run_id,generation FROM formal_runs WHERE workspace_id=? AND task_kind=? AND period_key=? AND generation>? ORDER BY generation DESC", (scope.workspace_id, kind, request["period_key"], head["generation"])).fetchall()
                for row in descendants:
                    descendant = self._run(db, scope, row[0])
                    if (descendant["status"] not in {"cancelled", "blocked", "failed"} and descendant.get("supersedes_run_id") == head["run_id"] and descendant.get("supersession_kind") == inferred and (inferred != "late_amendment" or descendant.get("source_fingerprint_sha256") == fingerprint)):
                        if descendant.get("source_selection") != selection:
                            raise XingshiSourceConflict("xingshi.formal.source_selection_conflict")
                        return descendant
                for row in descendants:
                    descendant = self._run(db, scope, row[0])
                    if descendant["status"] not in TERMINAL:
                        self._touch_run(db, descendant, now, status="cancelled", error_code="superseded_before_finalize")
                        self._cancel_steps(db, descendant["run_id"], now)
                        db.execute("DELETE FROM formal_staged_commit_payloads WHERE run_id=?", (descendant["run_id"],))
                generation = max((row[1] for row in descendants), default=head["generation"]) + 1
                request.update(supersedes_run_id=head["run_id"], supersession_kind=inferred)
            elif supplied_super is not None:
                raise XingshiSourceConflict("xingshi.formal.period_head_missing")
            run = {**request, "generation": generation, "status": "pending", "revision": 1,
                   "source_selection": selection, "source_manifest_sha256": None,
                   "source_fingerprint_sha256": fingerprint, "error_code": None,
                   "supersedes_run_id": request.get("supersedes_run_id"), "supersession_kind": request.get("supersession_kind"),
                   "created_at_unix_ms": now, "updated_at_unix_ms": now}
            try:
                self._save_run(db, run)
            except sqlite3.IntegrityError as exc:
                raise XingshiSourceConflict("xingshi.formal.claim_conflict") from exc
            if head_row is None:
                db.execute("INSERT INTO formal_period_heads VALUES (?,?,?,?,?,1,?)", (scope.workspace_id, kind, run["period_key"], run["run_id"], generation, now))
            return run

    def _step(self, db, run_id, step_id):
        row = db.execute("SELECT * FROM formal_steps WHERE run_id=? AND step_id=?", (run_id, step_id)).fetchone()
        if row is None:
            return None
        value = json.loads(row["record_json"])
        if any(value.get(key) != row[key] for key in ("run_id", "step_id", "step_kind", "status", "attempt")):
            raise XingshiIntegrityError("xingshi.formal.step_index_mismatch")
        return value

    def _save_step(self, db, step):
        try:
            db.execute("INSERT INTO formal_steps VALUES (?,?,?,?,?,?) ON CONFLICT(run_id,step_id) DO UPDATE SET step_kind=excluded.step_kind,status=excluded.status,attempt=excluded.attempt,record_json=excluded.record_json",
                       (step["run_id"], step["step_id"], step["step_kind"], step["status"], step["attempt"], _json(step)))
        except sqlite3.IntegrityError as exc:
            raise XingshiSourceConflict("xingshi.formal.step_kind_already_bound") from exc

    def get_step(self, scope, run_id, step_id):
        with self._transaction(scope, "read", write=False) as db:
            self._run(db, scope, run_id)
            return self._step(db, run_id, identifier(step_id))

    def list_steps(self, scope, run_id):
        with self._transaction(scope, "read", write=False) as db:
            self._run(db, scope, run_id)
            return [self._step(db, run_id, row[0]) for row in db.execute("SELECT step_id FROM formal_steps WHERE run_id=? ORDER BY step_id", (run_id,))]

    def cancel_run(self, scope, run_id, reason, *, expected_job_revision, now_unix_ms):
        """Original explicit abandonment, after the queue has stopped this job."""
        identifier(reason)
        checked_int(expected_job_revision, minimum=1)
        now = checked_int(now_unix_ms, minimum=1)
        with self._transaction(scope, "cancel_run") as db:
            run = self._run(db, scope, run_id)
            row = db.execute("SELECT workspace_id,state,revision,lease_owner,lease_expires_at_unix_ms FROM xingshi_job_queue WHERE job_id=?",
                             (run["job_id"],)).fetchone()
            if (row is None or row[0] != scope.workspace_id or row[1] not in {"cancelled", "failed"}
                    or row[2] != expected_job_revision or row[3] is not None or row[4] is not None):
                raise XingshiSourceConflict("xingshi.formal.cancel_job_changed")
            if run["status"] == "cancelled" and run["error_code"] == reason:
                db.execute("DELETE FROM formal_staged_commit_payloads WHERE run_id=?", (run_id,))
                return run
            if run["status"] in SUCCESS | {"cancelled"}:
                raise XingshiSourceConflict("xingshi.formal.cancel_terminal_run")
            if now < run["updated_at_unix_ms"]:
                raise XingshiSourceConflict("xingshi.formal.cancel_clock_changed")
            self._cancel_steps(db, run_id, now)
            for item in db.execute("SELECT step_id FROM formal_steps WHERE run_id=? AND status='cancelled'", (run_id,)).fetchall():
                step = self._step(db, run_id, item[0])
                step["error_code"] = reason
                self._save_step(db, step)
            self._touch_run(db, run, now, status="cancelled", error_code=reason)
            db.execute("DELETE FROM formal_staged_commit_payloads WHERE run_id=?", (run_id,))
            return run

    def start_step(self, scope, request, *, fence):
        if set(request) != {"run_id", "step_id", "step_kind", "attempt", "input_sha256", "input_artifact_refs", "now_unix_ms"}:
            raise XingshiInvalidRequest("xingshi.formal.invalid_start_step")
        identifier(request["step_id"])
        checked_hash(request["input_sha256"])
        checked_int(request["attempt"], minimum=1)
        now = checked_int(request["now_unix_ms"], minimum=1)
        if request["step_kind"] not in {item.value for item in original.XingshiFormalStepKind} or not isinstance(request["input_artifact_refs"], list) or len(request["input_artifact_refs"]) > 256:
            raise XingshiInvalidRequest()
        for ref in request["input_artifact_refs"]:
            identifier(ref)
        with self._transaction(scope, "start_step") as db:
            run = self._run(db, scope, request["run_id"])
            self._fence(db, scope, run, fence, now, allow_retry=True)
            if any(request[key] != fence[key] for key in ("step_id", "step_kind", "attempt")):
                raise XingshiLeaseConflict()
            if request["step_kind"] not in {"preflight", "source_manifest", BUSINESS_STEP[run["task_kind"]], "contribution_commit", "finalize"}:
                raise XingshiInvalidRequest("xingshi.formal.step_kind_mismatch")
            if request["step_kind"] == BUSINESS_STEP[run["task_kind"]]:
                self._source(db, scope, run)
                if request["input_sha256"] != run["source_manifest_sha256"]:
                    raise XingshiSourceConflict("xingshi.formal.step_input_changed")
            current = self._step(db, run["run_id"], request["step_id"])
            if current is not None:
                fixed = ("step_kind", "input_sha256", "input_artifact_refs")
                if any(current[key] != request[key] for key in fixed):
                    raise XingshiSourceConflict("xingshi.formal.step_input_changed")
                if current["status"] in SUCCESS or (current["status"] == "running" and current["attempt"] == request["attempt"]):
                    return current
                if request["attempt"] <= current["attempt"] or current["status"] not in {"running", "failed", "blocked"}:
                    raise XingshiSourceConflict("xingshi.formal.step_attempt_changed")
            step = {key: copy.deepcopy(request[key]) for key in ("run_id", "step_id", "step_kind", "attempt", "input_sha256", "input_artifact_refs")}
            step.update(status="running", output_sha256=None, output_artifact_ref=None, beichen_run_id=None,
                        error_code=None, started_at_unix_ms=now, finished_at_unix_ms=None)
            self._save_step(db, step)
            if run["status"] in {"pending", "failed", "blocked"}:
                self._touch_run(db, run, now, status="running", error_code=None)
            return step

    def finish_step(self, scope, request, *, fence):
        if set(request) != {"run_id", "step_id", "attempt", "input_sha256", "status", "output_sha256", "output_artifact_ref", "beichen_run_id", "error_code", "now_unix_ms"}:
            raise XingshiInvalidRequest("xingshi.formal.invalid_finish_step")
        checked_hash(request["input_sha256"])
        checked_int(request["attempt"], minimum=1)
        now = checked_int(request["now_unix_ms"], minimum=1)
        status = request["status"]
        if (status not in TERMINAL or (status in SUCCESS) != (request["output_sha256"] is not None)
                or (status in {"failed", "blocked"}) != (request["error_code"] is not None)):
            raise XingshiInvalidRequest("xingshi.formal.invalid_finish_step")
        if request["output_sha256"] is not None:
            checked_hash(request["output_sha256"])
        for key in ("output_artifact_ref", "beichen_run_id", "error_code"):
            if request[key] is not None:
                identifier(request[key])
        with self._transaction(scope, "finish_step") as db:
            run = self._run(db, scope, request["run_id"])
            self._fence(db, scope, run, fence, now)
            step = self._step(db, run["run_id"], request["step_id"])
            if step is None or any(step[key] != request[key] for key in ("attempt", "input_sha256")) or any(step[key] != fence[key] for key in ("step_id", "step_kind", "attempt")):
                raise XingshiSourceConflict("xingshi.formal.step_binding_mismatch")
            if step["status"] in TERMINAL:
                if any(step[key] != request[key] for key in ("status", "output_sha256", "output_artifact_ref", "beichen_run_id", "error_code")):
                    raise XingshiSourceConflict("xingshi.formal.step_terminal_changed")
                return step
            if step["status"] != "running":
                raise XingshiSourceConflict()
            if step["step_kind"] == BUSINESS_STEP[run["task_kind"]] and status in SUCCESS and request["beichen_run_id"] is None:
                raise XingshiSourceConflict("xingshi.formal.execution_not_registered")
            if request["beichen_run_id"] is not None:
                self._execution(db, scope, beichen_run_id=request["beichen_run_id"], expected_step=step)
            step.update({key: request[key] for key in ("status", "output_sha256", "output_artifact_ref", "beichen_run_id", "error_code")})
            step["finished_at_unix_ms"] = now
            self._save_step(db, step)
            if status in {"failed", "blocked", "cancelled"}:
                self._touch_run(db, run, now, status=status, error_code=request["error_code"])
                if status == "cancelled":
                    db.execute("DELETE FROM formal_staged_commit_payloads WHERE run_id=?", (run["run_id"],))
            return step

    complete_step = finish_step

    def reconcile_terminal_job_failure(self, scope, run_id, expected_job_revision, now_unix_ms):
        """Reconcile an exact stopped queue failure without committing any output."""
        checked_int(expected_job_revision, minimum=1)
        now = checked_int(now_unix_ms, minimum=1)
        with self._transaction(scope, "reconcile_terminal_job_failure") as db:
            return self._reconcile_terminal_job_failure(db, scope, run_id, expected_job_revision, now)

    def _reconcile_terminal_job_failure(self, db, scope, run_id, expected_job_revision, now):
        run = self._run(db, scope, run_id)
        job, row = self.jobs._load(db, scope, run["job_id"])
        self.jobs._revision(row, expected_job_revision)
        if (job["state"] != "failed" or row["lease_owner"] is not None
                or row["lease_expires_at_unix_ms"] is not None):
            raise XingshiSourceConflict("xingshi.formal.failure_job_changed")
        if (job["workspace_id"] != scope.workspace_id or job["created_by"] != scope.person_id
                or job["job_type"] != "xingshi.formal." + run["task_kind"]):
            raise XingshiIntegrityError("xingshi.formal.failure_binding_mismatch")
        if run["status"] == "failed":
            return False
        if run["status"] not in {"pending", "running"}:
            raise XingshiSourceConflict("xingshi.formal.failure_run_changed")
        if db.execute("SELECT 1 FROM run_receipts WHERE run_id=?", (run_id,)).fetchone():
            raise XingshiIntegrityError("xingshi.formal.failure_receipt_conflict")
        failed = [step for step in job["steps"] if step["state"] == "failed"]
        if len(failed) != 1 or failed[0]["error"] != job["error"]:
            raise XingshiIntegrityError("xingshi.formal.failure_step_mismatch")
        queue_step = failed[0]
        steps = [self._step(db, run_id, item[0]) for item in db.execute(
            "SELECT step_id FROM formal_steps WHERE run_id=?", (run_id,))]
        running = [step for step in steps if step["status"] == "running"]
        if len(running) > 1:
            raise XingshiIntegrityError("xingshi.formal.failure_step_mismatch")
        now = max(now, run["updated_at_unix_ms"], job["updated_at_unix_ms"])
        if running:
            step = running[0]
            expected_operation = "commit" if step["step_kind"] == "contribution_commit" else step["step_kind"]
            if (step["step_id"] != queue_step["step_id"] or step["attempt"] != queue_step["attempt"]
                    or queue_step["operation"] != "xingshi.formal." + expected_operation):
                raise XingshiIntegrityError("xingshi.formal.failure_step_mismatch")
            step.update(status="failed", error_code=job["error"]["code"], finished_at_unix_ms=now)
            self._save_step(db, step)
        elif any(step["step_id"] == queue_step["step_id"] for step in steps):
            raise XingshiIntegrityError("xingshi.formal.failure_step_mismatch")
        self._touch_run(db, run, now, status="failed", error_code=job["error"]["code"])
        return True

    def _cancel_steps(self, db, run_id, now):
        for row in db.execute("SELECT step_id FROM formal_steps WHERE run_id=?", (run_id,)).fetchall():
            step = self._step(db, run_id, row[0])
            if step["status"] not in TERMINAL:
                step.update(status="cancelled", finished_at_unix_ms=now)
                self._save_step(db, step)

    def bind_execution(self, scope, binding):
        required = {"formal_run_id", "job_id", "step_id", "attempt", "beichen_run_id", "input_sha256", "source_manifest_sha256", "reading_view_sha256", "root_event_id", "session_id", "auth_generation"}
        if not isinstance(binding, dict) or not required <= set(binding) or set(binding) - required - {"created_at_unix_ms"}:
            raise XingshiInvalidRequest("xingshi.formal.invalid_execution_binding")
        value = copy.deepcopy(binding)
        for key in required - {"attempt", "input_sha256", "source_manifest_sha256", "reading_view_sha256", "auth_generation"}:
            identifier(value[key])
        for key in ("input_sha256", "source_manifest_sha256", "reading_view_sha256"):
            checked_hash(value[key])
        checked_int(value["attempt"], minimum=1)
        checked_int(value["auth_generation"], minimum=1)
        if value["auth_generation"] != scope.auth_generation:
            raise XingshiAccessDenied()
        value.update(schema_version=2, workspace_id=scope.workspace_id, person_id=scope.person_id,
                     source_scope_id=scope.source_scope_id,
                     auth_session_id=scope.auth_session_id)
        value.setdefault("created_at_unix_ms", max(1, int(time.time() * 1000)))
        checked_int(value["created_at_unix_ms"], minimum=1)
        with self._transaction(scope, "bind_execution") as db:
            run = self._run(db, scope, value["formal_run_id"])
            self._eligible(db, scope, run)
            step = self._step(db, run["run_id"], value["step_id"])
            if (run["status"] != "running" or run["job_id"] != value["job_id"] or step is None
                    or step["status"] != "running" or step["step_kind"] != BUSINESS_STEP.get(run["task_kind"])
                    or step["attempt"] != value["attempt"] or step["input_sha256"] != value["source_manifest_sha256"]
                    or run["source_manifest_sha256"] != value["source_manifest_sha256"]):
                raise XingshiSourceConflict("xingshi.formal.execution_binding_mismatch")
            _, queue_row = self.jobs._load(db, scope, run["job_id"])
            live_fence = {"job_id": run["job_id"], "worker_id": queue_row["lease_owner"],
                          "step_id": step["step_id"], "step_kind": step["step_kind"], "attempt": step["attempt"]}
            self._fence(db, scope, run, live_fence, self.jobs._database_now(db))
            existing = db.execute("SELECT binding_json FROM xingshi_formal_executions WHERE beichen_run_id=? OR (formal_run_id=? AND step_id=? AND attempt=?)",
                                  (value["beichen_run_id"], run["run_id"], value["step_id"], value["attempt"])).fetchall()
            if existing:
                saved = json.loads(existing[0][0])
                keys = set(value) - {"created_at_unix_ms"}
                if len(existing) != 1 or any(saved.get(key) != value[key] for key in keys):
                    raise XingshiSourceConflict("xingshi.formal.execution_already_bound")
                return saved
            db.execute("INSERT INTO xingshi_formal_executions VALUES (?,?,?,?,?,?,?)",
                       (value["beichen_run_id"], scope.workspace_id, run["run_id"], value["job_id"], value["step_id"], value["attempt"], _json(value)))
            return value

    def assert_model_step(self, scope, run_id, step_id, source_manifest_sha256, *, attempt=None):
        with self._transaction(scope, "read_model_step", write=False) as db:
            run = self._run(db, scope, run_id)
            step = self._step(db, run_id, identifier(step_id))
            if (run["status"] != "running" or step is None or step["status"] != "running"
                    or step["step_kind"] != BUSINESS_STEP.get(run["task_kind"])
                    or step["input_sha256"] != source_manifest_sha256
                    or run["source_manifest_sha256"] != source_manifest_sha256
                    or (attempt is not None and step["attempt"] != attempt)):
                raise XingshiSourceConflict("xingshi.formal.execution_binding_mismatch")
            _, queue_row = self.jobs._load(db, scope, run["job_id"])
            self._fence(db, scope, run, {"job_id": run["job_id"], "worker_id": queue_row["lease_owner"],
                "step_id": step_id, "step_kind": step["step_kind"], "attempt": step["attempt"]}, self.jobs._database_now(db))
            return step

    def _execution(self, db, scope, *, beichen_run_id=None, formal_run_id=None, step_id=None, attempt=None, expected_step=None):
        if beichen_run_id is not None:
            row = db.execute("SELECT * FROM xingshi_formal_executions WHERE beichen_run_id=? AND workspace_id=?", (identifier(beichen_run_id), scope.workspace_id)).fetchone()
        else:
            if formal_run_id is None or step_id is None or attempt is None:
                raise XingshiInvalidRequest("xingshi.formal.execution_selector_missing")
            row = db.execute("SELECT * FROM xingshi_formal_executions WHERE formal_run_id=? AND step_id=? AND attempt=? AND workspace_id=?", (identifier(formal_run_id), identifier(step_id), checked_int(attempt, minimum=1), scope.workspace_id)).fetchone()
        if row is None:
            raise XingshiSourceConflict("xingshi.formal.execution_not_registered")
        value = json.loads(row["binding_json"])
        if (value.get("schema_version") != 2
                or not {"input_sha256", "source_manifest_sha256", "reading_view_sha256", "auth_generation", "auth_session_id", "root_event_id", "session_id"} <= set(value)
                or value.get("person_id") != scope.person_id or value.get("source_scope_id") != scope.source_scope_id
                or any(value.get(key) != row[key] for key in ("workspace_id", "formal_run_id", "step_id", "attempt", "beichen_run_id", "job_id"))):
            raise XingshiIntegrityError("xingshi.formal.execution_binding_corrupt")
        try:
            for key in ("input_sha256", "source_manifest_sha256", "reading_view_sha256"):
                checked_hash(value[key])
        except XingshiInvalidRequest as error:
            raise XingshiIntegrityError("xingshi.formal.execution_binding_corrupt") from error
        run = self._run(db, scope, value["formal_run_id"])
        if run["job_id"] != value["job_id"] or run["source_manifest_sha256"] != value["source_manifest_sha256"]:
            raise XingshiSourceConflict("xingshi.formal.execution_binding_mismatch")
        if expected_step is not None and (value["formal_run_id"] != expected_step["run_id"]
                or any(value[key] != expected_step[key] for key in ("step_id", "attempt"))
                or value["source_manifest_sha256"] != expected_step["input_sha256"]):
            raise XingshiSourceConflict("xingshi.formal.execution_binding_mismatch")
        if expected_step is not None and (value["auth_generation"] != scope.auth_generation or value["auth_session_id"] != scope.auth_session_id):
            raise XingshiAccessDenied()
        return value

    def get_execution(self, scope, *, beichen_run_id=None, formal_run_id=None, step_id=None, attempt=None):
        with self._transaction(scope, "read_execution", write=False) as db:
            return self._execution(db, scope, beichen_run_id=beichen_run_id, formal_run_id=formal_run_id, step_id=step_id, attempt=attempt)

    def _entity(self, db, scope, dataset, record_id):
        if dataset not in DATASETS:
            raise XingshiInvalidRequest("xingshi.formal.invalid_dataset")
        table, key = DATASETS[dataset]
        row = db.execute(f"SELECT * FROM {table} WHERE workspace_id=? AND {key}=?", (scope.workspace_id, record_id)).fetchone()
        if row is None:
            return None
        value = json.loads(row["record_json"])
        if value.get("workspace_id") != scope.workspace_id or value.get(key) != record_id or value.get("revision") != row["revision"]:
            raise XingshiIntegrityError("xingshi.formal.entity_index_mismatch")
        return value

    def get(self, scope, dataset, record_id):
        with self._transaction(scope, "read", write=False) as db:
            return self._entity(db, scope, dataset, record_id)

    def query(self, scope, dataset, *, limit=50, offset=0, query_text=None):
        if dataset not in DATASETS:
            raise XingshiInvalidRequest("xingshi.formal.invalid_dataset")
        checked_int(limit, minimum=1, maximum=100)
        checked_int(offset, minimum=0)
        if query_text is not None and (not isinstance(query_text, str) or not query_text or len(query_text.encode()) > 1024):
            raise XingshiInvalidRequest()
        table, key = DATASETS[dataset]
        with self._transaction(scope, "read", write=False) as db:
            where = "workspace_id=?"
            params = [scope.workspace_id]
            if query_text is not None:
                where += " AND instr(xingshi_lower(record_json),?)>0"
                params.append(query_text.lower())
            rows = db.execute(f"SELECT {key} FROM {table} WHERE {where} ORDER BY {key} LIMIT ? OFFSET ?", (*params, limit + 1, offset)).fetchall()
            records = [self._entity(db, scope, dataset, row[0]) for row in rows[:limit]]
            return {"dataset": dataset, "records": records, "limit": limit, "offset": offset,
                    "next_offset": offset + limit if len(rows) > limit else None, "truncated": len(rows) > limit}

    def _put_entity(self, db, scope, dataset, value, now, *, expected=None):
        table, key = DATASETS[dataset]
        record_id = value[key]
        current = self._entity(db, scope, dataset, record_id)
        if (current is None) != (expected is None) or (current is not None and current["revision"] != expected):
            raise XingshiSourceConflict("xingshi.formal.business_revision_conflict")
        value["workspace_id"] = scope.workspace_id
        value["created_at_unix_ms"] = current["created_at_unix_ms"] if current is not None else now
        value["revision"] = value["updated_at_unix_ms"] = max(now, expected + 1 if expected is not None else now, current["updated_at_unix_ms"] + 1 if current is not None else now)
        db.execute(f"INSERT INTO {table} VALUES (?,?,?,?) ON CONFLICT(workspace_id,{key}) DO UPDATE SET revision=excluded.revision,record_json=excluded.record_json", (scope.workspace_id, record_id, value["revision"], _json(value)))
        self._ledger(db, scope, table, record_id, value, now, "insert" if current is None else "update")
        return value

    def _ledger(self, db, scope, table, key, value, now, operation):
        db.execute("INSERT INTO backup_change_ledger(workspace_id,table_name,operation,row_key,row_json,changed_at_unix_ms) VALUES (?,?,?,?,?,?)", (scope.workspace_id, table, operation, key, _json(value), now))

    def _journal_snapshot(self, row):
        return {key: row.get(key) for key in ("journal_id", "title", "content", "period_start", "period_end", "last_month_plan_review", "new_month_plan", "source_refs", "origin_run_id", "revision")}

    def _target(self, db, scope, run):
        kind, period = run["task_kind"], run["period_key"]
        if kind in DAILY_KINDS:
            journal_id, current = "daily:" + kind + ":" + period, None
        else:
            journal_kind, journal_id, _, _ = original._expected_journal_binding(original.XingshiFormalTaskKind(kind), period)
            current = self._entity(db, scope, journal_kind + "_journals", journal_id)
        snapshot = self._journal_snapshot(current) if current is not None else None
        absence = original._target_journal_absence_proof_sha256(workspace_id=scope.workspace_id, task_kind=original.XingshiFormalTaskKind(kind), period_key=period, journal_id=journal_id) if snapshot is None else None
        return dto(original.XingshiTargetJournalBinding, {"journal_id": journal_id, "expected_revision": current["revision"] if current else None, "snapshot_sha256": self._hash(snapshot), "snapshot": snapshot, "absence_proof_sha256": absence}, self._canonical)

    def _memory_bundle(self, db, scope, run, now):
        from mobile_maintained_source import organizer_authority, source_dto
        cutoff, input_cutoff = self.memory_store._verified_heads(db, scope.workspace_id)
        selection_value = run.get("source_selection")
        if run["task_kind"] in ("monthly_journal", "yearly_journal") and selection_value:
            selection_value = {**selection_value, "source_ids": []}
        selection, start, end = normalize_selection(selection_value, run)
        selected_ids = selection["source_ids"] if selection else []
        for memory_id in selected_ids:
            if db.execute("SELECT 1 FROM formal_memory_identity_registry WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, memory_id)).fetchone() is None:
                raise XingshiSourceConflict("xingshi.formal.selected_memory_missing")
        rows = db.execute("""SELECT input.*,identity.experienced_at_unix_ms,memory.final_standard_information_json,
            memory.origin_m01_seq AS memory_origin_m01_seq
            FROM formal_memory_organizer_inputs input
            JOIN formal_memory_identity_registry identity ON identity.workspace_id=input.workspace_id AND identity.canonical_memory_id=input.canonical_memory_id
            JOIN formal_memory_records memory ON memory.workspace_id=input.workspace_id AND memory.canonical_memory_id=input.canonical_memory_id
            WHERE input.workspace_id=? AND input.organizer_input_seq<=? AND identity.experienced_at_unix_ms>=? AND identity.experienced_at_unix_ms<?
            AND (input.origin_kind<>'initial' OR input.origin_m01_seq<=?)
            AND NOT EXISTS(SELECT 1 FROM formal_run_input_consumptions consumed WHERE consumed.workspace_id=input.workspace_id AND consumed.period_kind=? AND consumed.organizer_input_seq=input.organizer_input_seq)
            ORDER BY input.organizer_input_seq""", (scope.workspace_id, input_cutoff, start, end, cutoff, run["task_kind"]))
        members = []
        authority = organizer_authority(self, db, scope)
        eligibility = self.memory_store._process_eligibility(db, scope,
            verification_context=self._verification_context(db, scope))
        for row in rows:
            if selected_ids and row["canonical_memory_id"] not in selected_ids:
                continue
            organizer_input = {**json.loads(self.memory_store._storage_input(db, scope.workspace_id,
                row["canonical_memory_id"], row["input_revision"], row["organizer_input_json"])),
                "final_standard_information": json.loads(self.memory_store._storage_snapshot(db, scope.workspace_id,
                    row["canonical_memory_id"], row["memory_origin_m01_seq"], row["final_standard_information_json"]))}
            organizer_input = source_dto(original.XingshiFormalMemoryOrganizerInput, organizer_input,
                business=self, scope=scope, connection=db, authority=authority)
            if not eligibility.process_eligible(organizer_input["zones"],
                    organizer_input["final_standard_information"]):
                continue
            if run["task_kind"] != "weekly_journal" and not model_visible(organizer_input["zones"]):
                continue
            if self._hash({key: value for key, value in organizer_input.items() if key != "input_sha256"}) != row["organizer_input_sha256"]:
                raise XingshiIntegrityError("xingshi.formal.organizer_input_hash_mismatch")
            if organizer_input["input_revision"] != row["input_revision"] or organizer_input["canonical_memory_id"] != row["canonical_memory_id"] or organizer_input["input_sha256"] != row["organizer_input_sha256"]:
                raise XingshiIntegrityError("xingshi.formal.organizer_input_index_mismatch")
            base = {key: row[key] for key in ("organizer_input_seq", "canonical_memory_id", "memory_revision", "origin_kind", "origin_m01_seq", "organizer_input_sha256")}
            members.append({**base, "member_sha256": self._hash(base), "organizer_input": organizer_input})
            if len(members) > 100000:
                raise XingshiInvalidRequest("xingshi.formal.source_record_limit_exceeded")
        manifest_base = {"m01_cutoff_seq": cutoff, "organizer_input_cutoff_seq": input_cutoff, "selection_rule_version": 1, "members": members}
        manifest = source_dto(original.XingshiFormalOrganizerInputManifest,
            {**manifest_base, "manifest_sha256": self._hash(manifest_base)},
            business=self, scope=scope, connection=db, authority=authority)
        base = {"schema_version": 3, **{key: run[key] for key in ("workspace_id", "task_kind", "period_key", "timezone_name", "window_start_unix_ms", "window_end_exclusive_unix_ms")}, "organizer_input_manifest": manifest}
        if selection is not None:
            base["source_selection"] = selection
        fingerprint = self._hash(base)
        bundle_base = {**base, "run_id": run["run_id"], "source_fingerprint_sha256": fingerprint, "target_journal_binding": self._target(db, scope, run)}
        bundle_hash = self._hash(bundle_base)
        return source_dto(original.XingshiFormalMemorySourceBundle,
            {**bundle_base, "bundle_id": "xmbundle_" + sha_parts(run["run_id"], run["period_key"], bundle_hash), "bundle_sha256": bundle_hash},
            business=self, scope=scope, connection=db, authority=authority)

    def freeze_source(self, scope, run_id, *, now_unix_ms, fence):
        now = checked_int(now_unix_ms, minimum=1)
        with self._transaction(scope, "freeze_source") as db:
            run = self._run(db, scope, run_id)
            self._fence(db, scope, run, fence, now)
            if fence["step_kind"] != "source_manifest":
                raise XingshiLeaseConflict()
            existing = db.execute("SELECT bundle_json,bundle_sha256 FROM formal_run_input_manifests WHERE run_id=?", (run_id,)).fetchone()
            if existing is not None:
                bundle = json.loads(existing[0])
                if bundle["bundle_sha256"] != existing[1]:
                    raise XingshiIntegrityError()
                return bundle
            if run["source_manifest_sha256"] is not None:
                raise XingshiIntegrityError("xingshi.formal.bound_source_without_freeze")
            if run["task_kind"] == "monthly_backup":
                raise XingshiInvalidRequest("xingshi.formal.backup_requires_backup_owner")
            memory_bundle = self._memory_bundle(db, scope, run, now)
            bundle = self._host_bundle(db, scope, run, memory_bundle) if run["task_kind"] in ("monthly_journal", "yearly_journal") else memory_bundle
            if run.get("source_fingerprint_sha256") not in (None, bundle["source_fingerprint_sha256"]):
                raise XingshiSourceConflict("xingshi.formal.source_fingerprint_changed")
            db.execute("INSERT INTO formal_run_input_manifests VALUES (?,?,?,?,?,?,?)", (run_id, scope.workspace_id, run["task_kind"], run["period_key"], _json(bundle), bundle["bundle_sha256"], now))
            for member in memory_bundle["organizer_input_manifest"]["members"]:
                db.execute("INSERT INTO formal_run_input_manifest_members VALUES (?,?,?,?,?,?)", (run_id, member["organizer_input_seq"], member["canonical_memory_id"], member["memory_revision"], member["origin_kind"], _json(member)))
            self._touch_run(db, run, now, source_fingerprint_sha256=bundle["source_fingerprint_sha256"])
            return bundle

    def _frozen_bundle(self, db, scope, run):
        row = db.execute("SELECT bundle_json,bundle_sha256 FROM formal_run_input_manifests WHERE run_id=? AND workspace_id=?", (run["run_id"], scope.workspace_id)).fetchone()
        if row is None:
            raise XingshiSourceConflict("xingshi.formal.source_not_frozen")
        value = json.loads(row[0])
        if value["bundle_sha256"] != row[1] or value["run_id"] != run["run_id"] or value["source_fingerprint_sha256"] != run["source_fingerprint_sha256"]:
            raise XingshiIntegrityError("xingshi.formal.frozen_source_corrupt")
        # The authenticated storage owner froze and admitted this immutable row.
        # Task reads retain its identity; memory maintenance owns body integrity.
        return value

    def _verify_bundle(self, value, *, connection=None, scope=None):
        from mobile_maintained_source import organizer_authority, source_dto
        authority = organizer_authority(self, connection, scope) if connection is not None and scope is not None else None
        def source_model(model, value):
            if authority is None:
                return dto(model, value, self._canonical)
            return source_dto(model, value, business=self, scope=scope,
                connection=connection, authority=authority)
        memory = value if value["schema_version"] == 3 else value["formal_memory_source_bundle"]
        normalized = source_model(original.XingshiFormalMemorySourceBundle, memory)
        if normalized != memory:
            raise XingshiIntegrityError("xingshi.formal.source_wire_mismatch")
        manifest = memory["organizer_input_manifest"]
        for member in manifest["members"]:
            member_base = {key: member[key] for key in ("organizer_input_seq", "canonical_memory_id", "memory_revision", "origin_kind", "origin_m01_seq", "organizer_input_sha256")}
            item = member["organizer_input"]
            if self._hash(member_base) != member["member_sha256"] or self._hash({key: item[key] for key in item if key != "input_sha256"}) != member["organizer_input_sha256"] or item["input_sha256"] != member["organizer_input_sha256"]:
                raise XingshiIntegrityError("xingshi.formal.frozen_member_hash_mismatch")
        if self._hash({key: item for key, item in manifest.items() if key != "manifest_sha256"}) != manifest["manifest_sha256"]:
            raise XingshiIntegrityError("xingshi.formal.frozen_manifest_hash_mismatch")
        memory_base = {key: item for key, item in memory.items() if key not in {"bundle_id", "bundle_sha256"}}
        if self._hash(memory_base) != memory["bundle_sha256"] or original.formal_memory_source_fingerprint_sha256(memory) != memory["source_fingerprint_sha256"] or memory["bundle_id"] != "xmbundle_" + sha_parts(memory["run_id"], memory["period_key"], memory["bundle_sha256"]):
            raise XingshiIntegrityError("xingshi.formal.frozen_memory_hash_mismatch")
        target = memory["target_journal_binding"]
        expected_absence = original._target_journal_absence_proof_sha256(workspace_id=memory["workspace_id"], task_kind=original.XingshiFormalTaskKind(memory["task_kind"]), period_key=memory["period_key"], journal_id=target["journal_id"]) if target["snapshot"] is None else None
        if self._hash(target["snapshot"]) != target["snapshot_sha256"] or target["absence_proof_sha256"] != expected_absence:
            raise XingshiIntegrityError("xingshi.formal.frozen_target_hash_mismatch")
        if value["schema_version"] != 3:
            normalized_host = source_model(original.XingshiHostBusinessBundleReceipt, value)
            base = {key: item for key, item in value.items() if key not in {"bundle_id", "bundle_sha256"} and not (key in ("source_weekly_period_keys", "source_monthly_period_keys") and not item)}
            if normalized_host != value or self._hash(base) != value["bundle_sha256"] or original.host_business_source_fingerprint_sha256(value) != value["source_fingerprint_sha256"] or value["bundle_id"] != "xbundle_" + sha_parts(value["run_id"], value["period_key"], value["bundle_sha256"]):
                raise XingshiIntegrityError("xingshi.formal.frozen_host_hash_mismatch")

    def prepare_payload(self, scope, run_id):
        from mobile_maintained_source import internal_source_dto
        with self._transaction(scope, "prepare", write=False) as db:
            run = self._run(db, scope, run_id)
            self._eligible(db, scope, run)
            if run["status"] != "running":
                raise XingshiSourceConflict("xingshi.formal.run_not_running")
            bundle = self._frozen_bundle(db, scope, run)
            fields = ("run_id", "workspace_id", "task_kind", "period_key", "generation", "supersedes_run_id", "supersession_kind", "source_fingerprint_sha256", "timezone_name", "window_start_unix_ms", "window_end_exclusive_unix_ms", "graph_id", "graph_hash", "binding_version", "prompt_bundle_hash", "output_contract_version", "route")
            wrapper_key = "host_business_bundle" if run["task_kind"] in ("monthly_journal", "yearly_journal") else "formal_memory_source_bundle"
            return internal_source_dto(original.XingshiFormalPreparePayload,
                {"schema_version": 1, **{key: run[key] for key in fields}, "target_journal_binding": bundle["target_journal_binding"], wrapper_key: {"bundle_id": bundle["bundle_id"], "bundle_sha256": bundle["bundle_sha256"], "frozen_bundle": bundle}},
                business=self, scope=scope, connection=db)

    def bind_source_receipt(self, scope, run_id, response, *, now_unix_ms, fence):
        now = checked_int(now_unix_ms, minimum=1)
        if not isinstance(response, dict) or set(response) != {"receipt_kind", "receipt"}:
            raise XingshiInvalidRequest("xingshi.formal.invalid_prepare_response")
        with self._transaction(scope, "bind_source") as db:
            run = self._run(db, scope, run_id)
            self._fence(db, scope, run, fence, now)
            if fence["step_kind"] != "source_manifest":
                raise XingshiLeaseConflict()
            bundle = self._frozen_bundle(db, scope, run)
            receipt = copy.deepcopy(response["receipt"])
            if run["task_kind"] in ("monthly_journal", "yearly_journal"):
                if response["receipt_kind"] != "host_business_projection":
                    raise XingshiInvalidRequest()
                view = validate_reading_view(receipt, bundle["bundle_id"], bundle["bundle_sha256"], self._canonical,
                    coverage_validator=validate_internal_reading_fragments)
                source_kind = "host_business_bundle"
                persisted = {"bundle": bundle, "reading_view": view}
            else:
                fields = {"schema_version", "run_id", "period_key", "source_fingerprint_sha256", "target_journal_binding", "manifest_ref", "manifest_sha256", "reading_view", "receipt_sha256"}
                if response["receipt_kind"] != "sidecar_manifest" or not isinstance(receipt, dict) or set(receipt) != fields:
                    raise XingshiInvalidRequest()
                identifier(receipt["manifest_ref"])
                checked_hash(receipt["manifest_sha256"])
                if (receipt["schema_version"] != 1 or receipt["run_id"] != run_id or receipt["period_key"] != run["period_key"]
                        or receipt["source_fingerprint_sha256"] != bundle["source_fingerprint_sha256"]
                        or not isinstance(receipt["target_journal_binding"], dict)
                        or any(receipt["target_journal_binding"].get(key) != bundle["target_journal_binding"].get(key)
                            for key in ("journal_id", "expected_revision"))):
                    raise XingshiSourceConflict("xingshi.formal.manifest_binding_mismatch")
                view = validate_reading_view(receipt["reading_view"], receipt["manifest_ref"], receipt["manifest_sha256"], self._canonical,
                    coverage_validator=validate_internal_reading_fragments)
                checked_hash(receipt["receipt_sha256"])
                source_kind = "formal_memory_bundle"
                persisted = {"bundle": bundle, "manifest": receipt}
            source_ref, source_hash = view["projection_ref"], view["projection_sha256"]
            frozen_refs = self._all_frozen_refs(bundle)
            if not set(view["allowed_source_refs"]) <= frozen_refs:
                raise XingshiSourceConflict("xingshi.formal.reading_view_source_escape")
            binding = {"source_kind": source_kind, "receipt": persisted}
            existing = db.execute("SELECT receipt_json,source_sha256 FROM formal_source_bindings WHERE run_id=?", (run_id,)).fetchone()
            if existing:
                if existing[1] != source_hash or run["source_manifest_sha256"] != source_hash:
                    raise XingshiSourceConflict("xingshi.formal.source_already_bound")
                return binding
            db.execute("INSERT INTO formal_source_bindings VALUES (?,?,?,?,?,?,?,?)", (scope.workspace_id, source_ref, run_id, source_kind, source_ref, source_hash, _json(binding), now))
            self._touch_run(db, run, now, source_manifest_sha256=source_hash)
            return binding

    def _all_frozen_refs(self, bundle):
        memory = bundle if bundle["schema_version"] == 3 else bundle["formal_memory_source_bundle"]
        refs = {item["canonical_memory_id"] for item in memory["organizer_input_manifest"]["members"]}
        if bundle["schema_version"] != 3:
            refs.update(item["origin_run_id"] for item in bundle["journals"])
            if bundle.get("prior_month_journal"):
                refs.add(bundle["prior_month_journal"]["origin_run_id"])
        return refs

    def _source(self, db, scope, run):
        row = db.execute("SELECT receipt_json,source_sha256,binding_id,source_ref,source_kind FROM formal_source_bindings WHERE run_id=? AND workspace_id=?", (run["run_id"], scope.workspace_id)).fetchone()
        if row is None or row[1] != run["source_manifest_sha256"]:
            raise XingshiSourceConflict("xingshi.formal.source_not_bound")
        source = json.loads(row[0])
        bundle = source["receipt"]["bundle"]
        if (bundle["run_id"] != run["run_id"] or bundle["workspace_id"] != scope.workspace_id
                or bundle["source_fingerprint_sha256"] != run["source_fingerprint_sha256"]):
            raise XingshiIntegrityError("xingshi.formal.bound_source_identity_changed")
        if source["source_kind"] == "formal_memory_bundle":
            if bundle["schema_version"] != 3:
                raise XingshiIntegrityError("xingshi.formal.bound_source_kind_invalid")
            manifest = source["receipt"]["manifest"]
            if manifest["run_id"] != run["run_id"] or manifest["period_key"] != run["period_key"] or manifest["source_fingerprint_sha256"] != bundle["source_fingerprint_sha256"]:
                raise XingshiIntegrityError("xingshi.formal.bound_manifest_changed")
            view = manifest["reading_view"]
        elif source["source_kind"] == "host_business_bundle":
            if bundle["schema_version"] != 2:
                raise XingshiIntegrityError("xingshi.formal.bound_source_kind_invalid")
            view = source["receipt"]["reading_view"]
        else:
            raise XingshiIntegrityError("xingshi.formal.bound_source_kind_invalid")
        if (view["projection_sha256"] != row[1] or view["projection_ref"] != row[2]
                or view["projection_ref"] != row[3] or source["source_kind"] != row[4]):
            raise XingshiIntegrityError("xingshi.formal.bound_projection_changed")
        return source

    def get_source_identity(self, scope, run_id):
        with self._transaction(scope, "read", write=False) as db:
            run = self._run(db, scope, run_id)
            row = db.execute("SELECT source_ref,source_sha256,source_kind FROM formal_source_bindings WHERE run_id=? AND workspace_id=?",
                (run_id, scope.workspace_id)).fetchone()
            if row is None or row["source_sha256"] != run["source_manifest_sha256"]:
                raise XingshiSourceConflict("xingshi.formal.source_not_bound")
            return dict(row)

    def _source_metadata(self, db, scope, run):
        """Read admitted refs/target versions, not model or frozen source bodies."""
        row = db.execute("""SELECT source_sha256,source_kind,
            json_extract(receipt_json,'$.receipt.bundle.schema_version') AS schema_version,
            json_extract(receipt_json,'$.receipt.bundle.target_journal_binding.journal_id') AS journal_id,
            json_extract(receipt_json,'$.receipt.bundle.target_journal_binding.expected_revision') AS expected_revision,
            json_extract(receipt_json,'$.receipt.bundle.target_journal_binding.snapshot.source_refs') AS historical_refs,
            json_extract(receipt_json,'$.receipt.manifest.reading_view.allowed_source_refs') AS memory_refs,
            json_extract(receipt_json,'$.receipt.reading_view.allowed_source_refs') AS host_refs,
            json_extract(receipt_json,'$.receipt.bundle.organizer_input_manifest.manifest_sha256') AS manifest_sha256,
            json_extract(receipt_json,'$.receipt.bundle.organizer_input_manifest.m01_cutoff_seq') AS m01_cutoff_seq,
            json_extract(receipt_json,'$.receipt.bundle.organizer_input_manifest.organizer_input_cutoff_seq') AS organizer_input_cutoff_seq
            FROM formal_source_bindings WHERE run_id=? AND workspace_id=?""", (run["run_id"], scope.workspace_id)).fetchone()
        if row is None or row["source_sha256"] != run["source_manifest_sha256"]:
            raise XingshiSourceConflict("xingshi.formal.source_not_bound")
        kind = row["source_kind"]
        if kind not in {"formal_memory_bundle", "host_business_bundle"}:
            raise XingshiIntegrityError("xingshi.formal.bound_source_kind_invalid")
        refs = json.loads(row["memory_refs"] if kind == "formal_memory_bundle" else row["host_refs"])
        target = {"journal_id": row["journal_id"], "expected_revision": row["expected_revision"],
            "snapshot": None if row["historical_refs"] is None else {"source_refs": json.loads(row["historical_refs"])} }
        bundle = {"schema_version": row["schema_version"], "target_journal_binding": target}
        if kind == "formal_memory_bundle":
            members = [dict(item) for item in db.execute("SELECT organizer_input_seq,canonical_memory_id,memory_revision FROM formal_run_input_manifest_members WHERE run_id=? ORDER BY organizer_input_seq",
                (run["run_id"],))]
            bundle["organizer_input_manifest"] = {key: row[key] for key in (
                "manifest_sha256", "m01_cutoff_seq", "organizer_input_cutoff_seq")}
            bundle["organizer_input_manifest"]["members"] = members
        view = {"allowed_source_refs": refs}
        receipt = {"bundle": bundle, "manifest": {"reading_view": view}} if kind == "formal_memory_bundle" else {"bundle": bundle, "reading_view": view}
        return {"source_kind": kind, "receipt": receipt}

    def get_source_binding(self, scope, run_id):
        with self._transaction(scope, "read", write=False) as db:
            return self._source(db, scope, self._run(db, scope, run_id))

    def record_barrier(self, scope, request, *, fence):
        if set(request) != {"run_id", "barrier_id", "barrier_kind", "status", "evidence", "now_unix_ms"}:
            raise XingshiInvalidRequest()
        identifier(request["barrier_id"])
        now = checked_int(request["now_unix_ms"], minimum=1)
        if request["barrier_kind"] not in {"source_frozen", "proposal_validated", "commit_applied", "weekly_runs_complete", "december_monthly_complete", "backup_verified"} or request["status"] not in {"satisfied", "blocked"} or len(canonical_bytes(request["evidence"], self._canonical)) > 262144:
            raise XingshiInvalidRequest()
        with self._transaction(scope, "record_barrier") as db:
            run = self._run(db, scope, request["run_id"])
            self._fence(db, scope, run, fence, now)
            receipt = {key: request[key] for key in ("run_id", "barrier_id", "barrier_kind", "status", "evidence")}
            receipt.update(evidence_sha256=self._hash(receipt["evidence"]), recorded_at_unix_ms=now)
            existing = db.execute("SELECT record_json FROM formal_barriers WHERE run_id=? AND barrier_id=?", (run["run_id"], receipt["barrier_id"])).fetchone()
            if existing:
                saved = json.loads(existing[0])
                if any(saved[key] != receipt[key] for key in receipt if key != "recorded_at_unix_ms"):
                    raise XingshiSourceConflict("xingshi.formal.barrier_changed")
                return saved
            try:
                db.execute("INSERT INTO formal_barriers VALUES (?,?,?,?,?)", (run["run_id"], receipt["barrier_id"], receipt["barrier_kind"], receipt["status"], _json(receipt)))
            except sqlite3.IntegrityError as exc:
                raise XingshiSourceConflict("xingshi.formal.barrier_kind_already_bound") from exc
            return receipt

    def _receipted_journal(self, db, scope, journal, journal_kind, *, source_run=None):
        source_run = source_run or self._run(db, scope, journal["origin_run_id"])
        receipt_row = db.execute("SELECT * FROM run_receipts WHERE run_id=?", (source_run["run_id"],)).fetchone()
        commits = [json.loads(row[0]) for row in db.execute("SELECT record_json FROM commit_receipts WHERE run_id=? ORDER BY commit_id", (source_run["run_id"],))]
        if receipt_row is None or source_run["status"] not in SUCCESS or source_run["task_kind"] != journal_kind + "_journal":
            raise XingshiIntegrityError("xingshi.formal.upstream_journal_receipt_missing")
        head = db.execute("SELECT head_run_id,head_generation FROM formal_period_heads WHERE workspace_id=? AND task_kind=? AND period_key=?", (scope.workspace_id, source_run["task_kind"], source_run["period_key"])).fetchone()
        if head is None or head[0] != source_run["run_id"] or head[1] != source_run["generation"]:
            raise XingshiIntegrityError("xingshi.formal.upstream_journal_head_mismatch")
        receipt = json.loads(receipt_row["record_json"])
        if (any(receipt.get(key) != receipt_row[key] for key in ("receipt_id", "run_id", "status"))
                or receipt["status"] != source_run["status"]
                or receipt["commit_ids"] != [item["commit_id"] for item in commits]
                or self._hash(receipt["result"]) != receipt["result_sha256"]):
            raise XingshiIntegrityError("xingshi.formal.upstream_journal_receipt_mismatch")
        if source_run["status"] == "completed_noop":
            if journal is not None or commits:
                raise XingshiIntegrityError("xingshi.formal.upstream_noop_has_outputs")
            snapshot, commit_ref = None, None
        else:
            if journal is None or journal["origin_run_id"] != source_run["run_id"] or journal["journal_id"] != source_run["period_key"] or len(commits) != 1:
                raise XingshiIntegrityError("xingshi.formal.upstream_journal_receipt_missing")
            _, _, period_start, period_end = original._expected_journal_binding(
                original.XingshiFormalTaskKind(source_run["task_kind"]), source_run["period_key"])
            if journal["period_start"] != period_start or journal["period_end"] != period_end:
                raise XingshiIntegrityError("xingshi.formal.upstream_journal_period_mismatch")
            commit = commits[0]
            if commit["run_id"] != source_run["run_id"] or commit["commit_sha256"] != self._hash([commit[key] for key in ("commit_id", "run_id", "step_id", "output_sha256", "row_counts")]):
                raise XingshiIntegrityError("xingshi.formal.upstream_commit_hash_mismatch")
            snapshot = {"kind": journal_kind, **self._journal_snapshot(journal)}
            commit_ref = {key: commit[key] for key in ("commit_id", "run_id", "step_id", "output_sha256", "commit_sha256")}
        return (
            snapshot, commit_ref,
            {**{key: receipt[key] for key in ("receipt_id", "run_id", "status", "result_sha256", "completed_at_unix_ms")}, "task_kind": source_run["task_kind"], "period_key": source_run["period_key"]},
        )

    def _receipted_period(self, db, scope, period, journal_kind):
        row = db.execute("""SELECT head.head_run_id FROM formal_period_heads head
            JOIN formal_runs run ON run.run_id=head.head_run_id
            JOIN run_receipts receipt ON receipt.run_id=run.run_id
            WHERE head.workspace_id=? AND head.task_kind=? AND head.period_key=?
              AND run.status IN ('completed','completed_noop')""",
            (scope.workspace_id, journal_kind + "_journal", period)).fetchone()
        if row is None:
            return None
        source_run = self._run(db, scope, row[0])
        if source_run["period_key"] != period:
            raise XingshiIntegrityError("xingshi.formal.upstream_journal_period_mismatch")
        journal = self._entity(db, scope, journal_kind + "_journals", period)
        if journal is not None and journal["origin_run_id"] != source_run["run_id"] and source_run["status"] == "completed_noop":
            journal = None
        return source_run, self._receipted_journal(db, scope, journal, journal_kind, source_run=source_run)

    def _previous_monthly_period(self, db, scope, run):
        row = db.execute("""SELECT source.period_key FROM formal_period_heads head
            JOIN formal_runs source ON source.run_id=head.head_run_id
            JOIN run_receipts receipt ON receipt.run_id=source.run_id
            WHERE head.workspace_id=? AND head.task_kind='monthly_journal'
              AND source.run_id<>? AND source.status IN ('completed','completed_noop')
              AND json_extract(source.record_json,'$.window_end_exclusive_unix_ms')<=?
            ORDER BY json_extract(source.record_json,'$.window_end_exclusive_unix_ms') DESC,
                     source.period_key DESC,source.run_id LIMIT 1""",
            (scope.workspace_id, run["run_id"], run["window_start_unix_ms"])).fetchone()
        return row[0] if row is not None else None

    def _host_bundle(self, db, scope, run, memory_bundle):
        from mobile_maintained_source import host_source_coverage_sha256, source_dto
        monthly = run["task_kind"] == "monthly_journal"
        lower_kind = "weekly" if monthly else "monthly"
        selection, start, end = normalize_selection(run.get("source_selection"), run)
        selected_ids = selection["source_ids"] if selection else []
        settings = db.execute("SELECT created_at_unix_ms FROM formal_settings WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
        if settings is None:
            raise XingshiIntegrityError("xingshi.formal.settings_missing")
        periods_to_check = []
        if monthly:
            first = date.fromisoformat(run["period_key"] + "-01")
            sunday = first + timedelta(days=(6 - first.weekday()) % 7)
            while sunday.month == first.month:
                iso = sunday.isocalendar()
                periods_to_check.append(f"{iso.year:04}-W{iso.week:02}")
                sunday += timedelta(days=7)
        else:
            source_year = f"{int(run['period_key']) - 1:04d}"
            start, end = period_window("yearly_journal", source_year, run["timezone_name"])
            if selected_ids and not original._valid_yearly_source_periods(source_year, selected_ids):
                raise XingshiInvalidRequest("xingshi.formal.yearly_selected_month_outside_previous_year")
            periods_to_check = [source_year + f"-{month:02}" for month in range(1, 13)]
        journals, commits, receipts, periods = [], {}, {}, []
        for period in periods_to_check:
            _, lower_end = period_window(lower_kind + "_journal", period, run["timezone_name"])
            covered_end = lower_end - 1
            if (monthly and lower_end <= settings[0]) or not start <= covered_end < end or (selected_ids and period not in selected_ids):
                continue
            frozen = self._receipted_period(db, scope, period, lower_kind)
            if frozen is None:
                continue
            source_run, (snapshot, commit, receipt) = frozen
            if monthly:
                if not run["window_start_unix_ms"] < source_run["window_end_exclusive_unix_ms"] <= run["window_end_exclusive_unix_ms"]:
                    continue
            elif not start <= source_run["window_start_unix_ms"] < end:
                continue
            periods.append(period)
            if snapshot is not None:
                journals.append(snapshot)
            if commit is not None:
                commits[commit["commit_id"]] = commit
            receipts[receipt["run_id"]] = receipt
        prior_period = self._previous_monthly_period(db, scope, run) if monthly else None
        prior = None
        if monthly:
            if prior_period is not None:
                _, (prior, commit, receipt) = self._receipted_period(db, scope, prior_period, "monthly")
                if commit is not None:
                    commits[commit["commit_id"]] = commit
                receipts[receipt["run_id"]] = receipt
        periods.sort()
        coverage_fields = {"task_kind": run["task_kind"], "period_key": run["period_key"], "source_period_keys": periods if monthly else [], "source_weekly_period_keys": [], "source_monthly_period_keys": [] if monthly else periods}
        base = {"schema_version": 2, "run_id": run["run_id"], "workspace_id": scope.workspace_id,
                **coverage_fields, "formal_memory_source_fingerprint_sha256": memory_bundle["source_fingerprint_sha256"], "formal_memory_source_bundle": memory_bundle,
                "coverage_sha256": host_source_coverage_sha256(**coverage_fields),
                "trigger_run_id": None, "prior_month_period_key": prior_period, "prior_month_journal": prior,
                "target_journal_binding": memory_bundle["target_journal_binding"],
                "journals": sorted(journals, key=lambda item: (item["kind"], item["period_start"], item["journal_id"])),
                "commit_receipts": sorted(commits.values(), key=lambda item: item["commit_id"]),
                "run_receipts": sorted(receipts.values(), key=lambda item: item["run_id"])}
        if selection is not None:
            base["source_selection"] = selection
        base["source_fingerprint_sha256"] = original.host_business_source_fingerprint_sha256(base)
        fingerprint = {key: value for key, value in base.items()
                       if not (key in ("source_weekly_period_keys", "source_monthly_period_keys") and not value)}
        bundle_hash = self._hash(fingerprint)
        return source_dto(original.XingshiHostBusinessBundleReceipt,
            {**base, "bundle_id": "xbundle_" + sha_parts(run["run_id"], run["period_key"], bundle_hash), "bundle_sha256": bundle_hash},
            business=self, scope=scope, connection=db)

    def _allowed_refs(self, source):
        receipt = source["receipt"]
        view = receipt["manifest"]["reading_view"] if source["source_kind"] == "formal_memory_bundle" else receipt["reading_view"]
        refs = set(view["allowed_source_refs"])
        target_snapshot = receipt["bundle"]["target_journal_binding"]["snapshot"]
        if target_snapshot is not None:
            refs.update(target_snapshot["source_refs"])
        return refs

    def stage_proposal(self, scope, run_id, envelope):
        """Validate a task-bound envelope; durable publication is commit/finalize."""
        payload, output_hash = proposal(envelope, self._canonical)
        with self._transaction(scope, "validate_proposal", write=False) as db:
            run = self._run(db, scope, run_id)
            self._eligible(db, scope, run)
            step = self._step(db, run_id, payload["step_id"])
            if run["status"] != "running" or step is None or step["step_kind"] != BUSINESS_STEP.get(run["task_kind"]) or step["status"] not in {"running", "completed", "completed_noop"}:
                raise XingshiSourceConflict("xingshi.formal.proposal_step_mismatch")
            self._execution(db, scope, formal_run_id=run_id, step_id=step["step_id"], attempt=step["attempt"], expected_step=step)
            self._validate_envelope(db, scope, run, step, payload)
        return {"envelope": payload, "output_sha256": output_hash, "commit_id": "xcommit_" + sha_parts(run_id, payload["step_id"], output_hash)}

    def _validate_envelope(self, db, scope, run, step, payload):
        from mobile_formal_business_contract import is_mobile_proposal
        mobile_contract = is_mobile_proposal(payload)
        if payload["run_id"] != run["run_id"] or payload["source_manifest_sha256"] != run["source_manifest_sha256"] or step["input_sha256"] != run["source_manifest_sha256"]:
            raise XingshiSourceConflict("xingshi.formal.proposal_source_mismatch")
        source = self._source_metadata(db, scope, run)
        allowed = self._allowed_refs(source)
        arrays = {key for key in ("events", "cognitions", "cognition_revisions", "relationships", "temporary_knowledge", "organizations", "organization_memberships", "journals") if payload[key]}
        expected = {
            "daily_event": {"events"},
            "daily_cognition_and_temporary_knowledge": {"cognitions", "cognition_revisions", "temporary_knowledge"},
            "daily_relationship_and_organization": {"relationships", "organizations", "organization_memberships"},
            "weekly_journal": {"journals"}, "monthly_journal": {"journals"}, "yearly_journal": {"journals"},
        }[run["task_kind"]]
        if not arrays <= expected:
            raise XingshiInvalidRequest("xingshi.formal.proposal_task_kind_mismatch")
        for key in arrays - {"cognition_revisions"}:
            for item in payload[key]:
                if not set(item["source_refs"]) <= allowed:
                    raise XingshiSourceConflict("xingshi.formal.proposal_source_escape")
        for item in payload["relationships"]:
            for patch in item.get("person_relationship_patches", []):
                if not set(patch.get("source_refs") or []) <= allowed:
                    raise XingshiSourceConflict("xingshi.formal.proposal_source_escape")
        if run["task_kind"].endswith("journal"):
            if len(payload["journals"]) != 1:
                raise XingshiInvalidRequest("xingshi.formal.one_journal_required")
            journal = payload["journals"][0]
            journal_kind, journal_id, start, end = original._expected_journal_binding(original.XingshiFormalTaskKind(run["task_kind"]), run["period_key"])
            target = source["receipt"]["bundle"]["target_journal_binding"]
            if (journal["kind"] != journal_kind or journal["journal_id"] != journal_id or journal["period_start"] != start or journal["period_end"] != end or journal.get("expected_revision") != target["expected_revision"]):
                raise XingshiSourceConflict("xingshi.formal.journal_target_mismatch")
            historical = target["snapshot"]["source_refs"] if target["snapshot"] else []
            if not mobile_contract and not set(historical) <= set(journal["source_refs"]):
                raise XingshiSourceConflict("xingshi.formal.journal_history_source_lost")
            current = self._entity(db, scope, journal_kind + "_journals", journal_id)
            if (current["revision"] if current else None) != target["expected_revision"]:
                raise XingshiSourceConflict("xingshi.formal.journal_revision_changed")
        for event in payload["events"]:
            if event.get("existing_event_id"):
                current = self._entity(db, scope, "events", event["existing_event_id"])
                if current is None or current["revision"] != event["expected_revision"]:
                    raise XingshiSourceConflict("xingshi.formal.event_revision_changed")
        for cognition in payload["cognitions"]:
            current = self._entity(db, scope, "cognitions", cognition["payload"]["cognition_id"])
            if (current["revision"] if current else None) != cognition.get("expected_revision"):
                raise XingshiSourceConflict("xingshi.formal.cognition_revision_changed")
        for knowledge in payload["temporary_knowledge"]:
            self._validate_knowledge_operation(db, scope, knowledge)
        for revision in payload["cognition_revisions"]:
            declared = {old["cognition_id"] for old in revision["all_old_refs"]}
            operated = {item for operation in revision["operations"] for item in operation["old_cognition_ids"]}
            if declared != operated:
                raise XingshiInvalidRequest("xingshi.formal.cognition_old_set_mismatch")
            for old in revision["all_old_refs"]:
                current = self._entity(db, scope, "cognitions", old["cognition_id"])
                if current is None or current["revision"] != old["revision"]:
                    raise XingshiSourceConflict("xingshi.formal.cognition_old_revision_changed")
        for organization in payload["organizations"]:
            current = self._entity(db, scope, "organizations", organization["organization_id"])
            if (current["revision"] if current else None) != organization.get("expected_revision"):
                raise XingshiSourceConflict("xingshi.formal.organization_revision_changed")
        for relationship in payload["relationships"]:
            self._validate_relationship_snapshot(db, scope, relationship)
        for membership in payload["organization_memberships"]:
            if membership.get("target_person_id") is None:
                continue
            current = self._entity(db, scope, "relationships", membership["target_person_id"])
            if current is None or current["person_id"] != membership["target_person_id"]:
                raise XingshiSourceConflict("xingshi.formal.relationship_target_missing")
            if current["revision"] != membership.get("expected_person_revision"):
                raise XingshiSourceConflict("xingshi.formal.membership_person_revision_changed")

    def _validate_knowledge_operation(self, db, scope, item):
        current = self._entity(db, scope, "temporary_knowledge", item["knowledge_id"])
        operation = item.get("knowledge_action", "create")
        if operation == "create":
            if current is not None and not self._same_knowledge_content(current, item):
                raise XingshiSourceConflict("xingshi.formal.knowledge_id_collision_use_update")
            return current
        if current is None:
            raise XingshiSourceConflict("xingshi.formal.knowledge_target_missing")
        if current["revision"] != item.get("expected_revision"):
            raise XingshiSourceConflict("xingshi.formal.knowledge_revision_changed")
        return current

    @staticmethod
    def _same_knowledge_content(current, item):
        return all(current.get(field) == item.get(field) for field in
            ("content", "classification_basis", "notes", "tags"))

    def _validated_nodes(self, db, scope, run, nodes):
        if not isinstance(nodes, list) or len(nodes) != 1:
            raise XingshiInvalidRequest("xingshi.formal.one_proposal_node_required")
        tuples, envelopes = [], []
        for node in nodes:
            if set(node) != {"run_id", "source_manifest_sha256", "parent_step_id", "parent_output_sha256", "batches"} or node["run_id"] != run["run_id"] or node["source_manifest_sha256"] != run["source_manifest_sha256"]:
                raise XingshiSourceConflict("xingshi.formal.proposal_node_mismatch")
            parent = self._step(db, run["run_id"], node["parent_step_id"])
            if parent is None or parent["status"] not in SUCCESS or parent["step_kind"] != BUSINESS_STEP[run["task_kind"]] or parent["output_sha256"] != node["parent_output_sha256"]:
                raise XingshiSourceConflict("xingshi.formal.proposal_parent_mismatch")
            self._execution(db, scope, beichen_run_id=parent["beichen_run_id"], expected_step=parent)
            tuples.append([node["parent_step_id"], node["parent_output_sha256"], "", ""])
            if not isinstance(node["batches"], list):
                raise XingshiInvalidRequest()
            for batch in node["batches"]:
                value = batch.get("envelope") if isinstance(batch, dict) and "envelope" in batch else batch
                envelope, output_hash = proposal(value, self._canonical)
                if envelope["step_id"] != parent["step_id"]:
                    raise XingshiSourceConflict("xingshi.formal.proposal_step_mismatch")
                if isinstance(batch, dict) and "envelope" in batch and (set(batch) != {"envelope", "output_sha256", "commit_id"} or batch["output_sha256"] != output_hash or batch["commit_id"] != "xcommit_" + sha_parts(run["run_id"], envelope["step_id"], output_hash)):
                    raise XingshiSourceConflict("xingshi.formal.proposal_batch_hash_mismatch")
                self._validate_envelope(db, scope, run, parent, envelope)
                tuples.append([node["parent_step_id"], node["parent_output_sha256"], envelope["step_id"], output_hash])
                envelopes.append(envelope)
        if len(tuples) != len({tuple(item) for item in tuples}):
            raise XingshiInvalidRequest("xingshi.formal.duplicate_proposal_batch")
        return envelopes, self._hash(sorted(tuples))

    def _row_counts(self, envelopes):
        counts = {}
        pairs = {"events": "event_records", "cognitions": "cognition_records", "cognition_revisions": "cognition_revision_ledger", "relationships": "relationship_records", "temporary_knowledge": "temporary_knowledge_records", "organizations": "social_organizations", "organization_memberships": "social_organization_memberships"}
        for envelope in envelopes:
            for key, table in pairs.items():
                counts[table] = counts.get(table, 0) + len(envelope[key])
            counts["cognition_fast_map"] = counts.get("cognition_fast_map", 0) + len(envelope["cognitions"])
            counts["relationship_person_edges"] = counts.get("relationship_person_edges", 0) + sum(len(item.get("person_relationship_patches") or []) for item in envelope["relationships"])
            for journal in envelope["journals"]:
                table = journal["kind"] + "_journals"
                counts[table] = counts.get(table, 0) + 1
        return {key: value for key, value in sorted(counts.items()) if value > 0}

    def commit_staged(self, scope, run_id, commit_step_id, nodes, *, now_unix_ms, fence):
        now = checked_int(now_unix_ms, minimum=1)
        with self._transaction(scope, "commit_staged") as db:
            run = self._run(db, scope, run_id)
            self._fence(db, scope, run, fence, now)
            step = self._step(db, run_id, commit_step_id)
            if fence["step_id"] != commit_step_id or fence["step_kind"] != COMMIT_STEP or step is None or step["status"] != "running" or step["attempt"] != fence["attempt"]:
                raise XingshiLeaseConflict()
            envelopes, aggregate_hash = self._validated_nodes(db, scope, run, nodes)
            if step["input_sha256"] != aggregate_hash:
                raise XingshiSourceConflict("xingshi.formal.aggregate_input_changed")
            counts = self._row_counts(envelopes)
            self._fence(db, scope, run, fence, now)
            if not counts:
                return None
            commit_id = "commit_" + sha_parts(run_id, commit_step_id, aggregate_hash)
            existing = db.execute("SELECT record_json FROM commit_receipts WHERE run_id=? AND step_id=?", (run_id, commit_step_id)).fetchone()
            if existing:
                value = json.loads(existing[0])
                if value["commit_id"] != commit_id or value["output_sha256"] != aggregate_hash or value["row_counts"] != counts:
                    raise XingshiSourceConflict("xingshi.formal.commit_already_bound")
                return value
            epoch = db.execute("SELECT current_set_epoch FROM cognition_workspace_epochs WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
            if epoch is None:
                raise XingshiIntegrityError()
            cognition_epoch = epoch[0] if any(item["cognitions"] or item["cognition_revisions"] for item in envelopes) else None
            receipt = {"commit_id": commit_id, "run_id": run_id, "step_id": commit_step_id,
                       "output_sha256": aggregate_hash, "row_counts": counts, "committed_at_unix_ms": now}
            receipt["commit_sha256"] = self._hash([commit_id, run_id, commit_step_id, aggregate_hash, counts])
            db.execute("INSERT INTO formal_staged_commit_payloads VALUES (?,?,?,?,?,?,?)", (commit_id, run_id, scope.workspace_id, _json(envelopes), self._hash(envelopes), cognition_epoch, now))
            db.execute("INSERT INTO commit_receipts VALUES (?,?,?,?)", (commit_id, run_id, commit_step_id, _json(receipt)))
            return receipt

    commit_staged_proposals = commit_staged

    def get_commit_receipts(self, scope, run_id):
        with self._transaction(scope, "read", write=False) as db:
            self._run(db, scope, run_id)
            return [json.loads(row[0]) for row in db.execute("SELECT record_json FROM commit_receipts WHERE run_id=? ORDER BY commit_id", (run_id,))]

    def get_run_receipt(self, scope, run_id):
        with self._transaction(scope, "read", write=False) as db:
            self._run(db, scope, run_id)
            return self._run_receipt(db, run_id)

    def _run_receipt(self, db, run_id):
        row = db.execute("SELECT record_json FROM run_receipts WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        value = json.loads(row[0])
        if self._hash(value["result"]) != value["result_sha256"]:
            raise XingshiIntegrityError("xingshi.formal.run_receipt_hash_mismatch")
        return value

    def finalize_run(self, scope, run_id, status, result, *, now_unix_ms, fence):
        now = checked_int(now_unix_ms, minimum=1)
        if status not in SUCCESS:
            raise XingshiInvalidRequest("xingshi.formal.invalid_finalize_status")
        result_hash = self._hash(result)
        with self._transaction(scope, "finalize") as db:
            run = self._run(db, scope, run_id)
            existing = db.execute("SELECT record_json FROM run_receipts WHERE run_id=?", (run_id,)).fetchone()
            if existing is not None:
                saved = json.loads(existing[0])
                if saved["status"] != status or saved["result_sha256"] != result_hash or saved["result"] != result:
                    raise XingshiSourceConflict("xingshi.formal.finalize_result_changed")
                return saved
            self._fence(db, scope, run, fence, now)
            if fence["step_kind"] != "finalize":
                raise XingshiLeaseConflict()
            final_step = self._step(db, run_id, fence["step_id"])
            if final_step is None or final_step["step_kind"] != "finalize" or final_step["status"] != "running" or final_step["attempt"] != fence["attempt"]:
                raise XingshiLeaseConflict()
            if run["task_kind"] == "monthly_backup":
                raise XingshiInvalidRequest("xingshi.formal.backup_requires_backup_owner")
            source = self._source(db, scope, run)
            staged = db.execute("SELECT * FROM formal_staged_commit_payloads WHERE run_id=? ORDER BY commit_id", (run_id,)).fetchall()
            for row in staged:
                envelopes = json.loads(row["proposal_envelopes_json"])
                if row["workspace_id"] != scope.workspace_id or self._hash(envelopes) != row["payload_sha256"]:
                    raise XingshiIntegrityError("xingshi.formal.staging_hash_mismatch")
                if row["expected_cognition_epoch"] is not None:
                    epoch = db.execute("SELECT current_set_epoch FROM cognition_workspace_epochs WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
                    if epoch is None or epoch[0] != row["expected_cognition_epoch"]:
                        raise XingshiSourceConflict("xingshi.formal.cognition_epoch_changed")
                for envelope in envelopes:
                    checked_payload, _ = proposal(envelope, self._canonical)
                    if checked_payload != envelope:
                        raise XingshiIntegrityError("xingshi.formal.staging_wire_changed")
                    parent = self._step(db, run_id, envelope["step_id"])
                    self._validate_envelope(db, scope, run, parent, envelope)
                    self._apply_envelope(db, scope, run, envelope, row["commit_id"], now)
            commits = [json.loads(row[0]) for row in db.execute("SELECT record_json FROM commit_receipts WHERE run_id=? ORDER BY commit_id", (run_id,))]
            steps = [self._step(db, run_id, row[0]) for row in db.execute("SELECT step_id FROM formal_steps WHERE run_id=?", (run_id,))]
            expected_steps = {"preflight", "source_manifest", BUSINESS_STEP[run["task_kind"]], COMMIT_STEP}
            completed_steps = {item["step_kind"] for item in steps if item["status"] in SUCCESS}
            if completed_steps != expected_steps or any(item["status"] not in SUCCESS and item != final_step for item in steps):
                raise XingshiSourceConflict("xingshi.formal.finalize_steps_incomplete")
            barriers = [json.loads(row[0]) for row in db.execute("SELECT record_json FROM formal_barriers WHERE run_id=? ORDER BY barrier_id", (run_id,))]
            expected_barriers = {"source_frozen", "proposal_validated", "commit_applied"}
            if run["task_kind"] == "monthly_journal":
                expected_barriers.add("weekly_runs_complete")
            elif run["task_kind"] == "yearly_journal":
                expected_barriers.add("december_monthly_complete")
            if any(item["status"] != "satisfied" or self._hash(item["evidence"]) != item["evidence_sha256"] for item in barriers) or not expected_barriers <= {item["barrier_kind"] for item in barriers}:
                raise XingshiSourceConflict("xingshi.formal.finalize_barriers_incomplete")
            if run["task_kind"] in DAILY_KINDS:
                if status == "completed" and (len(commits) != 1 or len(staged) != 1):
                    raise XingshiSourceConflict("xingshi.formal.finalize_commit_incomplete")
                if status == "completed_noop" and (commits or not any(item["barrier_kind"] == "proposal_validated" and isinstance(item["evidence"], dict) and item["evidence"].get("proposal_count") == 0 for item in barriers)):
                    raise XingshiSourceConflict("xingshi.formal.finalize_noop_unproven")
            else:
                journals = []
                for dataset in ("weekly_journals", "monthly_journals", "yearly_journals"):
                    table, key = DATASETS[dataset]
                    journals.extend((dataset, json.loads(row[0])) for row in db.execute(f"SELECT record_json FROM {table} WHERE workspace_id=? AND json_extract(record_json,'$.origin_run_id')=?", (scope.workspace_id, run_id)))
                if status != "completed" or len(commits) != 1 or len(staged) != 1 or len(journals) != 1 or journals[0][0] != run["task_kind"].replace("_journal", "_journals"):
                    raise XingshiSourceConflict("xingshi.formal.finalize_journal_incomplete")
            summary = {item["barrier_id"]: {"kind": item["barrier_kind"], "status": item["status"], "evidence_sha256": item["evidence_sha256"]} for item in barriers}
            receipt = {"receipt_id": "xreceipt_" + sha_parts(run_id, status, result_hash), "run_id": run_id,
                       "status": status, "barrier_summary": summary, "commit_ids": [item["commit_id"] for item in commits],
                       "result": result, "result_sha256": result_hash, "completed_at_unix_ms": now}
            self._fence(db, scope, run, fence, now)
            db.execute("INSERT INTO run_receipts VALUES (?,?,?,?)", (receipt["receipt_id"], run_id, status, _json(receipt)))
            self._activate_source(db, scope, run, source, receipt, now)
            final_step.update(status="completed", output_sha256=result_hash, output_artifact_ref=receipt["receipt_id"], error_code=None, finished_at_unix_ms=now)
            self._save_step(db, final_step)
            self._touch_run(db, run, now, status=status, error_code=None)
            changed = db.execute("UPDATE formal_period_heads SET head_run_id=?,head_generation=?,revision=revision+1,updated_at_unix_ms=? WHERE workspace_id=? AND task_kind=? AND period_key=? AND head_run_id=?", (run_id, run["generation"], now, scope.workspace_id, run["task_kind"], run["period_key"], run.get("supersedes_run_id") or run_id)).rowcount
            if changed != 1:
                raise XingshiSourceConflict("xingshi.formal.period_head_changed")
            db.execute("DELETE FROM formal_staged_commit_payloads WHERE run_id=?", (run_id,))
            if run.get("supersedes_run_id"):
                db.execute("DELETE FROM formal_staged_commit_payloads WHERE run_id=?", (run["supersedes_run_id"],))
            return receipt

    def _source_activation(self, run, source, status, now):
        bundle = source["receipt"]["bundle"]
        memory = bundle if bundle["schema_version"] == 3 else None
        manifest = memory["organizer_input_manifest"] if memory else None
        last = manifest["members"][-1] if manifest and manifest["members"] else None
        return {"run_id": run["run_id"], "workspace_id": run["workspace_id"],
                "task_kind": run["task_kind"], "period_key": run["period_key"], "status": status,
                "manifest_sha256": manifest["manifest_sha256"] if manifest else run["source_fingerprint_sha256"],
                "m01_cutoff_seq": manifest["m01_cutoff_seq"] if manifest else 0,
                "organizer_input_cutoff_seq": manifest["organizer_input_cutoff_seq"] if manifest else 0,
                "last_organizer_input_seq": last["organizer_input_seq"] if last else None,
                "last_memory_id": last["canonical_memory_id"] if last else None,
                "last_memory_revision": last["memory_revision"] if last else None,
                "activated_at_unix_ms": now}

    def _activate_source(self, db, scope, run, source, receipt, now):
        activation = self._source_activation(run, source, receipt["status"], now)
        db.execute("INSERT INTO formal_run_source_activations VALUES (?,?,?,?,?,?)", (run["run_id"], scope.workspace_id, run["task_kind"], run["period_key"], receipt["status"], _json(activation)))
        bundle = source["receipt"]["bundle"]
        manifest = bundle["organizer_input_manifest"] if bundle["schema_version"] == 3 else None
        if manifest is not None:
            for member in manifest["members"]:
                existing = db.execute("SELECT run_id FROM formal_run_input_consumptions WHERE workspace_id=? AND period_kind=? AND organizer_input_seq=?", (scope.workspace_id, run["task_kind"], member["organizer_input_seq"])).fetchone()
                if existing is not None:
                    raise XingshiSourceConflict("xingshi.formal.input_already_consumed")
                db.execute("INSERT INTO formal_run_input_consumptions VALUES (?,?,?,?,?,?)", (scope.workspace_id, run["task_kind"], member["organizer_input_seq"], run["run_id"], "consumed", now))

    def get_source_activation(self, scope, run_id):
        with self._transaction(scope, "read", write=False) as db:
            run = self._run(db, scope, run_id)
            return self._get_source_activation(db, scope, run)

    def _get_source_activation(self, db, scope, run):
        run_id = run["run_id"]
        row = db.execute("SELECT * FROM formal_run_source_activations WHERE run_id=? AND workspace_id=?", (run_id, scope.workspace_id)).fetchone()
        if row is None:
            if run["status"] in SUCCESS:
                raise XingshiIntegrityError("xingshi.formal.source_activation_missing")
            return None
        receipt_row = db.execute("SELECT * FROM run_receipts WHERE run_id=?", (run_id,)).fetchone()
        if receipt_row is None:
            raise XingshiIntegrityError("xingshi.formal.source_activation_receipt_missing")
        receipt = json.loads(receipt_row["record_json"])
        if (receipt["run_id"] != run_id or receipt["status"] != run["status"]
                or receipt["status"] not in SUCCESS or receipt_row["status"] != receipt["status"]
                or receipt_row["receipt_id"] != receipt["receipt_id"]
                or self._hash(receipt["result"]) != receipt["result_sha256"]):
            raise XingshiIntegrityError("xingshi.formal.source_activation_receipt_mismatch")
        source = self._source(db, scope, run)
        expected = self._source_activation(run, source, receipt["status"], receipt["completed_at_unix_ms"])
        value = json.loads(row["record_json"])
        if value != expected or any(value[key] != row[key] for key in ("run_id", "workspace_id", "task_kind", "period_key", "status")):
            raise XingshiIntegrityError("xingshi.formal.source_activation_mismatch")
        bundle = source["receipt"]["bundle"]
        if bundle["schema_version"] == 3:
            for member in bundle["organizer_input_manifest"]["members"]:
                consumed = db.execute("SELECT run_id,disposition,consumed_at_unix_ms FROM formal_run_input_consumptions WHERE workspace_id=? AND period_kind=? AND organizer_input_seq=?", (scope.workspace_id, run["task_kind"], member["organizer_input_seq"])).fetchone()
                if consumed is None or tuple(consumed) != (run_id, "consumed", receipt["completed_at_unix_ms"]):
                    raise XingshiIntegrityError("xingshi.formal.source_consumption_mismatch")
        return value

    def _completed_projection(self, db, scope, run_id):
        run = self._run(db, scope, run_id)
        receipt = self._run_receipt(db, run_id)
        activation = self._get_source_activation(db, scope, run)
        if (run["status"] not in SUCCESS or receipt is None or activation is None
                or receipt["run_id"] != run_id or receipt["status"] != run["status"]
                or any(activation.get(key) != run[key] for key in ("run_id", "workspace_id", "task_kind", "period_key"))
                or activation.get("status") != run["status"]):
            raise XingshiIntegrityError("xingshi.formal.manual_progress_unconfirmed")
        return {"run_id": run_id, "period_key": run["period_key"],
            "last_completed_at_unix_ms": checked_int(receipt["completed_at_unix_ms"], minimum=1),
            "organized_through_unix_ms": normalize_selection(run.get("source_selection"), run)[2] - 1}

    def get_completed_projection(self, scope, run_id):
        with self._transaction(scope, "manual_read", write=False) as db:
            return self._completed_projection(db, scope, run_id)

    def get_progress(self, scope, task_kind, period_key):
        with self._transaction(scope, "read", write=False) as db:
            # Organizer progress needs a real plan/claim lease and organizer receipt.
            # A manual formal activation is not an automatic organizer settlement.
            raise XingshiInvalidRequest("xingshi.formal.organizer_progress_unavailable")

    def get_period_head(self, scope, task_kind, period_key):
        with self._transaction(scope, "read", write=False) as db:
            row = db.execute("SELECT * FROM formal_period_heads WHERE workspace_id=? AND task_kind=? AND period_key=?", (scope.workspace_id, task_kind, period_key)).fetchone()
            if row is None:
                return {"task_kind": task_kind, "period_key": period_key, "head": None, "formal_completion_confirmed": False}
            run = self._run(db, scope, row["head_run_id"])
            if run["task_kind"] != task_kind or run["period_key"] != period_key or run["generation"] != row["head_generation"]:
                raise XingshiIntegrityError("xingshi.formal.period_head_binding_mismatch")
            receipt_row = db.execute("SELECT record_json FROM run_receipts WHERE run_id=?", (run["run_id"],)).fetchone()
            receipt = json.loads(receipt_row[0]) if receipt_row else None
            job, _ = self.jobs._load(db, scope, run["job_id"])
            if job["job_type"] != "xingshi.formal." + task_kind or job["created_by"] != scope.person_id:
                raise XingshiIntegrityError("xingshi.formal.period_head_job_mismatch")
            if receipt is not None and (receipt["run_id"] != run["run_id"] or receipt["status"] != run["status"] or receipt["status"] not in SUCCESS or self._hash(receipt["result"]) != receipt["result_sha256"]):
                raise XingshiIntegrityError("xingshi.formal.period_head_receipt_mismatch")
            if run["status"] in SUCCESS and receipt is None:
                raise XingshiIntegrityError("xingshi.formal.period_head_receipt_missing")
            confirmed = receipt is not None and run["status"] in SUCCESS and receipt["status"] == run["status"] and self._hash(receipt["result"]) == receipt["result_sha256"]
            head = {"run_id": run["run_id"], "job_id": run["job_id"], "generation": run["generation"], "run_status": run["status"], "run_revision": run["revision"], "updated_at_unix_ms": run["updated_at_unix_ms"], "head_revision": row["revision"], "receipt_id": receipt["receipt_id"] if receipt else None, "receipt_status": receipt["status"] if receipt else None, "completed_at_unix_ms": receipt["completed_at_unix_ms"] if receipt else None, "job": job}
            return {"task_kind": task_kind, "period_key": period_key, "head": head, "formal_completion_confirmed": confirmed}
