"""Bounded, durable Android delivery of original terminal Xingshi facts."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from core.beichen_hub.contracts import (
    ActorKind, ActorReference, ControlMode, EventType, ExecutionContext, InboundEvent,
    SessionContext, SessionScope, SourceContext, SystemEventPayload, TextContentPart,
)

from core.beichen_hub.xingshi_notice_policy import (
    XingshiNotice, build_xingshi_notice_event,
)
from xingshi_contracts import XingshiAccessDenied, XingshiIntegrityError


NOTICE_MAX_ATTEMPTS = 3
NOTICE_RETRY_MS = 30_000
_DDL = """CREATE TABLE IF NOT EXISTS mobile_xingshi_notices (
    workspace_id TEXT NOT NULL, notice_id TEXT PRIMARY KEY, notice_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','accepted','exhausted')),
    attempts INTEGER NOT NULL, available_at_unix_ms INTEGER NOT NULL,
    notification_run_id TEXT, error_code TEXT, updated_at_unix_ms INTEGER NOT NULL)"""


class AndroidFormalAttention(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal[1]
    kind: Literal["formal_attention"]
    notice_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    actor_id: str = Field(min_length=1, max_length=160)
    workspace_id: str = Field(min_length=1, max_length=160)
    fact_source: Literal["checkpoint", "organizer_admission"] = "checkpoint"
    formal_run_id: str | None = Field(default=None, min_length=1, max_length=160)
    queue_job_id: str | None = Field(default=None, min_length=1, max_length=160)
    queue_revision: int | None = Field(default=None, gt=0)
    checkpoint_revision: int | None = Field(default=None, gt=0)
    queue_state: Literal["queued", "running"] | None = None
    formal_status: Literal["pending", "running", "completed", "completed_noop"] | None = None
    plan_id: str | None = Field(default=None, min_length=1, max_length=160)
    plan_updated_at_unix_ms: int | None = Field(default=None, gt=0)
    claim_lease_id: str | None = Field(default=None, min_length=1, max_length=160)
    failure_receipt_id: str | None = Field(default=None, min_length=1, max_length=160)
    dispatch_state: str = Field(min_length=1, max_length=64)
    error_code: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.:-]+$")
    effect_state: Literal["unknown", "checkpoint_observed", "not_submitted"]
    recorded_at_unix_ms: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_identity(self):
        checkpoint = (self.formal_run_id, self.queue_job_id, self.queue_revision,
            self.checkpoint_revision, self.queue_state, self.formal_status)
        admission = (self.plan_id, self.plan_updated_at_unix_ms, self.claim_lease_id, self.failure_receipt_id)
        if self.fact_source == "checkpoint":
            valid = all(value is not None for value in checkpoint) and all(value is None for value in admission)
        else:
            valid = (all(value is None for value in checkpoint) and all(value is not None for value in admission)
                and self.effect_state == "not_submitted" and self.dispatch_state == "not_registered")
        if not valid:
            raise ValueError("attention fact binding mismatch")
        if self.notice_id != _attention_id(self):
            raise ValueError("attention identity mismatch")
        return self


def _attention_id(value):
    get = value.get if isinstance(value, dict) else lambda key: getattr(value, key)
    if get("fact_source") == "organizer_admission":
        names = ("actor_id", "workspace_id", "plan_id", "plan_updated_at_unix_ms",
            "claim_lease_id", "failure_receipt_id", "error_code")
    else:
        names = ("actor_id", "workspace_id", "formal_run_id", "queue_job_id", "queue_revision",
            "checkpoint_revision", "error_code")
    return hashlib.sha256("\0".join(["formal_attention", *(str(get(key)) for key in names)]).encode("utf-8")).hexdigest()


def _notice_from_json(encoded):
    value = json.loads(encoded)
    return AndroidFormalAttention.model_validate(value) if value.get("kind") == "formal_attention" else XingshiNotice.model_validate(value)


def _attention_event(notice):
    source = "beichen.android.xingshi.attention"
    identity = {"owner_id": notice.actor_id, "workspace_id": notice.workspace_id}
    text = ("Android formal organizing needs inspection. This is not a terminal formal failure or a retry request. "
        "The original job/checkpoint still owns execution; effects may be unknown. Do not resubmit, reopen "
        "a plan, or assume an absent response was delivered. Inspect the exact run and checkpoint first. "
        "A completed local checkpoint must not be executed again. Android has no desktop default-repair port. "
        "This fact grants no tool permission and does not change the original task, watermarks, or queue.\n"
        + notice.model_dump_json())
    if notice.fact_source == "organizer_admission":
        text = ("Android organizer admission failed before any formal Run or queue job was registered. "
            "This is an actual failed plan receipt, not a formal Run failure, response, or ACK. "
            "No formal effects were submitted. Inspect the exact failed plan and its CAS revision; "
            "only an informed explicit recover_plan can reopen the original dependency position. "
            "Reopening creates no execution and must not enable disabled switches. Android has no desktop "
            "default-repair port. This fact grants no permission.\n" + notice.model_dump_json())
    return InboundEvent(event_id="evt_" + notice.notice_id[:32],
        deduplication_key="xingshi-attention:" + notice.notice_id, event_type=EventType.SYSTEM_EVENT,
        occurred_at=datetime.fromtimestamp(notice.recorded_at_unix_ms / 1000, timezone.utc),
        source=SourceContext(adapter="beichen_internal", instance_id=source, module_id=source,
            external_event_id=notice.notice_id, metadata=identity),
        actor=ActorReference(kind=ActorKind.SERVICE, external_id=source, metadata=identity),
        session=SessionContext(session_id=f"xingshi-notice:{notice.actor_id}:{notice.workspace_id}",
            scope=SessionScope.INTERNAL, thread_id=notice.notice_id, metadata=identity), reply_target=None,
        execution=ExecutionContext(control_mode=ControlMode.WORKSPACE),
        payload=SystemEventPayload(event_name=source, content=[TextContentPart(text=text)],
            data={"notice": notice.model_dump(mode="json")}),
        metadata={"android_xingshi_attention": notice.notice_id})


def enqueue_formal_attention(host, business, record):
    """Capture actual current checkpoint truth; never settle or replay its job."""
    scope = host.scope
    with business._transaction(scope, "notice_attention") as db:
        table = "mobile_formal_automatic_invocations"
        row = db.execute(f"SELECT record_json,revision FROM {table} WHERE workspace_id=? AND run_id=?",
            (scope.workspace_id, record["run_id"])).fetchone()
        if row is None or row["revision"] != record["revision"] or json.loads(row["record_json"]) != record:
            raise XingshiIntegrityError("xingshi.notice_checkpoint_changed")
        if (record.get("trigger_kind") != "scheduled" or not record["failure_code"]
                or (record["auth_session_id"], record["auth_generation"]) != (scope.auth_session_id, scope.auth_generation)):
            raise XingshiAccessDenied("xingshi.notice_scope_changed")
        run = business._run(db, scope, record["run_id"])
        job, _ = business.jobs._load(db, scope, record["job_id"])
        if run["status"] not in {"pending", "running", "completed", "completed_noop"} or job["state"] not in {"queued", "running"}:
            return None
        if job["created_by"] != scope.person_id or run["job_id"] != job["job_id"]:
            raise XingshiIntegrityError("xingshi.notice_terminal_binding_invalid")
        observed = db.execute("SELECT 1 FROM formal_steps WHERE run_id=? AND status IN ('completed','completed_noop') AND step_id=?",
            (run["run_id"], job["current_step_id"])).fetchone() is not None
        data = {"schema_version": 1, "kind": "formal_attention", "actor_id": scope.person_id,
            "workspace_id": scope.workspace_id, "formal_run_id": run["run_id"],
            "queue_job_id": job["job_id"], "queue_revision": job["revision"],
            "checkpoint_revision": record["revision"], "queue_state": job["state"],
            "formal_status": run["status"], "dispatch_state": record["dispatch_state"],
            "error_code": record["failure_code"], "recorded_at_unix_ms": host.now(),
            "effect_state": "checkpoint_observed" if observed else "unknown" if record["ticket"] is not None
                or record["dispatch_state"] in {"dispatching", "uncertain"} else "not_submitted"}
        data["notice_id"] = _attention_id(data)
        notice = AndroidFormalAttention.model_validate(data)
        db.execute(_DDL)
        db.execute("INSERT OR IGNORE INTO mobile_xingshi_notices VALUES(?,?,?,'pending',0,?,NULL,NULL,?)",
            (scope.workspace_id, notice.notice_id, notice.model_dump_json(), host.now(), host.now()))
    delivery = getattr(host, "_formal_notices", None)
    if delivery is not None:
        delivery.signal()
    return notice.notice_id


def enqueue_organizer_admission_attention(host, store, plan):
    """An unbound failed plan is real evidence, but never a fabricated Run failure."""
    with store.transaction() as db:
        notice_id = _enqueue_organizer_admission_attention(db, host, store, plan)
    delivery = getattr(host, "_formal_notices", None)
    if delivery is not None:
        delivery.signal()
    return notice_id


def _enqueue_organizer_admission_attention(db, host, store, plan):
    scope = host.scope
    row = db.execute("SELECT * FROM mobile_organizer_plans WHERE workspace_id=? AND plan_id=?",
        (scope.workspace_id, plan["plan_id"])).fetchone()
    receipt = db.execute("SELECT * FROM mobile_organizer_receipts WHERE workspace_id=? AND plan_id=? ORDER BY rowid DESC LIMIT 1",
        (scope.workspace_id, plan["plan_id"])).fetchone()
    if (row is None or row["status"] != "failed" or receipt is None or receipt["status"] != "failed"
            or receipt["claim_lease_id"] != plan["lease_id"]):
        raise XingshiIntegrityError("xingshi.notice_plan_changed")
    result = json.loads(receipt["result_json"])
    if (store.business._hash(result) != receipt["result_sha256"] or result.get("formal_run_id") is not None
            or result.get("unknown_effects") is not False or result.get("error_code") != row["error_code"]
            or db.execute("SELECT 1 FROM mobile_organizer_plan_run_bindings WHERE plan_id=? AND claim_lease_id=?",
                (plan["plan_id"], plan["lease_id"])).fetchone() is not None):
        raise XingshiIntegrityError("xingshi.notice_plan_binding_invalid")
    from mobile_formal_automatic import scheduled_run_id
    expected = scheduled_run_id(scope.workspace_id, plan["plan_id"], plan["lease_id"])
    if db.execute("SELECT 1 FROM formal_runs WHERE workspace_id=? AND run_id=?", (scope.workspace_id, expected)).fetchone():
        raise XingshiIntegrityError("xingshi.notice_plan_binding_invalid")
    data = {"schema_version": 1, "kind": "formal_attention", "fact_source": "organizer_admission",
        "actor_id": scope.person_id, "workspace_id": scope.workspace_id, "plan_id": row["plan_id"],
        "plan_updated_at_unix_ms": row["updated_at_unix_ms"], "claim_lease_id": plan["lease_id"],
        "failure_receipt_id": receipt["receipt_id"], "error_code": row["error_code"],
        "dispatch_state": "not_registered", "effect_state": "not_submitted", "recorded_at_unix_ms": host.now()}
    data["notice_id"] = _attention_id(data)
    notice = AndroidFormalAttention.model_validate(data)
    db.execute(_DDL)
    db.execute("INSERT OR IGNORE INTO mobile_xingshi_notices VALUES(?,?,?,'pending',0,?,NULL,NULL,?)",
        (scope.workspace_id, notice.notice_id, notice.model_dump_json(), host.now(), host.now()))
    return notice.notice_id


def enqueue_formal_failure_notice(host, business, run_id):
    """Only a real terminal failure is eligible; cancellation is not failure."""
    with business._transaction(host.scope, "notice_enqueue") as db:
        notice_id = _enqueue_formal_failure_notice(db, host, business, run_id)
    delivery = getattr(host, "_formal_notices", None)
    if delivery is not None:
        delivery.signal()
    return notice_id


def _enqueue_formal_failure_notice(db, host, business, run_id):
    scope = host.scope
    run = business._run(db, scope, run_id)
    job, row = business.jobs._load(db, scope, run["job_id"])
    if (run["status"] != "failed" or job["state"] != "failed"
            or job["created_by"] != scope.person_id
            or job["job_type"] != "xingshi.formal." + run["task_kind"]
            or row["lease_owner"] is not None or row["lease_expires_at_unix_ms"] is not None):
        raise XingshiIntegrityError("xingshi.notice_terminal_binding_invalid")
    failed = [step for step in job["steps"] if step["state"] == "failed"]
    if len(failed) != 1 or not job["error"]:
        raise XingshiIntegrityError("xingshi.notice_terminal_binding_invalid")
    step = failed[0]
    source_id = f'{job["job_id"]}:{job["revision"]}'
    notice_id = hashlib.sha256("\0".join(("formal_failed", scope.person_id,
        scope.workspace_id, source_id)).encode("utf-8")).hexdigest()
    notice = XingshiNotice(schema_version=1, kind="formal_failed", notice_id=notice_id,
        source_id=source_id, actor_id=scope.person_id, workspace_id=scope.workspace_id,
        recorded_at_unix_ms=job["updated_at_unix_ms"], data={
            "database_workspace_id": scope.workspace_id, "formal_run_id": run_id,
            "queue_job_id": job["job_id"], "queue_revision": job["revision"], "queue_state": "failed",
            "task_kind": run["task_kind"], "period_key": run["period_key"],
            "step_id": step["step_id"], "operation": step["operation"],
            "attempt_count": step["attempt"], "max_attempts": step["max_attempts"],
            "error_code": job["error"]["code"]})
    encoded = notice.model_dump_json()
    db.execute(_DDL)
    db.execute("INSERT OR IGNORE INTO mobile_xingshi_notices VALUES(?,?,?,'pending',0,?,NULL,NULL,?)",
        (scope.workspace_id, notice_id, encoded, host.now(), host.now()))
    saved = db.execute("SELECT notice_json FROM mobile_xingshi_notices WHERE notice_id=?",
        (notice_id,)).fetchone()
    if saved[0] != encoded:
        raise XingshiIntegrityError("xingshi.notice_identity_conflict")
    return notice_id


class MobileXingshiNotices:
    def __init__(self, host, *, execution_admission, request_tick):
        if not callable(execution_admission) or not callable(request_tick):
            raise TypeError("notice delivery needs native admission and tick ports")
        self._root_host = host if getattr(host, "namespace_registry", None) is not None else None
        self.host = host.cognition_view() if self._root_host is not None else host
        self.scope = self.host.scope
        self._admission, self._request_tick = execution_admission, request_tick
        self._lock = threading.RLock()
        self._closed = False
        self._candidate_active = False
        self._blocked = False
        self._reason = None

    def signal(self):
        if not self._closed:
            self._request_tick()

    def _rows(self):
        if self._closed or self.host._closed or self.host.scope != self.scope:
            return []
        if self._root_host is not None:
            self._root_host.namespace_registry.require_active()
            rows = []
            for scope in self._root_host.cognition_scopes:
                view = self._root_host.cognition_view(scope)
                business = view.ensure_business()
                with business._transaction(scope, "notice_read", write=False) as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_xingshi_notices' AND type='table'").fetchone():
                        rows.extend(dict(row) for row in db.execute("SELECT * FROM mobile_xingshi_notices WHERE workspace_id=?",
                                                                   (scope.workspace_id,)))
            return sorted(rows, key=lambda row: (row["available_at_unix_ms"], row["notice_id"]))
        business = self.host.ensure_business()
        with business._transaction(self.scope, "notice_read", write=False) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_xingshi_notices' AND type='table'").fetchone() is None:
                return []
            return [dict(row) for row in db.execute("SELECT * FROM mobile_xingshi_notices WHERE workspace_id=? ORDER BY available_at_unix_ms,notice_id",
                (self.scope.workspace_id,))]

    def submit_connector_event(self, notice):
        """Local counterpart of the original trusted connector submission port."""
        if self.host.scope != self.scope or self.host._closed:
            raise XingshiAccessDenied("xingshi.notice_scope_changed")
        event = _attention_event(notice) if isinstance(notice, AndroidFormalAttention) else build_xingshi_notice_event(notice)
        with self.host.identity.authenticated_operation():
            self.host.governance.authorize(self.scope, action="xingshi.notice.submit")
            trusted = self.host.governance.trusted_host_scope(event.session.session_id)
        event = event.model_copy(update={"source": event.source.model_copy(update={"metadata": {
            **event.source.metadata, "beichen_trusted_host_scope": trusted}})})
        if not self.is_registered_event(event):
            raise XingshiIntegrityError("xingshi.notice_scope_changed")
        submission = self.host.app.runtime.submit_event_with_acceptance(event)
        if not submission.accepted:
            raise XingshiIntegrityError("beichen.xingshi.notice_not_accepted")
        run_id = str(submission.run_id)
        record = self.host.app.runtime_state.run_repository.get(run_id)
        root = record.root_event
        if (not run_id or not self.is_registered_event(root)
                or root.payload.data.get("notice") != notice.model_dump(mode="json")
                or root.event_id != event.event_id or root.deduplication_key != event.deduplication_key):
            raise XingshiIntegrityError("beichen.xingshi.notice_delivery_unconfirmed")
        return {"notice_id": notice.notice_id, "accepted": True,
            "notification_run_id": run_id, "duplicate": submission.duplicate}

    def is_registered_event(self, event):
        if (not isinstance(event, InboundEvent) or not isinstance(event.payload, SystemEventPayload)
                or self._closed or self.host.scope != self.scope):
            return False
        try:
            data = event.payload.data.get("notice")
            if not isinstance(data, dict):
                return False
            notice = AndroidFormalAttention.model_validate(data) if data.get("kind") == "formal_attention" else XingshiNotice.model_validate(data)
            row = next((item for item in self._rows() if item["notice_id"] == notice.notice_id), None)
            if row is None or json.loads(row["notice_json"]) != data:
                return False
            base = _attention_event(notice) if isinstance(notice, AndroidFormalAttention) else build_xingshi_notice_event(notice)
            trusted = self.host.governance.trusted_host_scope(base.session.session_id)
            expected = base.model_copy(update={"source": base.source.model_copy(update={"metadata": {
                **base.source.metadata, "beichen_trusted_host_scope": trusted}})})
            return event.model_dump(exclude={"received_at"}) == expected.model_dump(exclude={"received_at"})
        except (ValueError, TypeError, XingshiAccessDenied):
            return False

    def tick_once(self):
        with self._lock:
            if self._closed:
                return self.status()
            self._blocked = False
            if self._reason == "xingshi.notice.native_admission_denied":
                self._reason = None
            now = self.host.now()
            due = next((row for row in self._rows() if row["state"] == "pending"
                and row["available_at_unix_ms"] <= now), None)
            if due is None:
                return self.status()
            if self._root_host is not None:
                scopes = [scope for scope in self._root_host.cognition_scopes if scope.workspace_id == due["workspace_id"]]
                if len(scopes) != 1:
                    raise XingshiAccessDenied("xingshi.notice_scope_changed")
                self.host = self._root_host.cognition_view(scopes[0])
                self.scope = self.host.scope
            business = self.host.ensure_business()
            if due["attempts"] >= NOTICE_MAX_ATTEMPTS:
                with business._transaction(self.scope, "notice_attempt_unconfirmed") as db:
                    db.execute("UPDATE mobile_xingshi_notices SET state='exhausted',error_code='beichen.xingshi.notice_last_attempt_unconfirmed',updated_at_unix_ms=? WHERE notice_id=? AND state='pending'",
                        (now, due["notice_id"]))
                return self.status()
            selected_host, selected_scope = self.host, self.scope
            self._candidate_active = True
            try:
                if (self.host.app is None or self.host.app.runtime.lifecycle_status.value != "running"
                        or self._admission() is not True):
                    self._blocked = True
                    self._reason = "xingshi.notice.native_admission_denied"
                    return self.status()
                if self._closed:
                    return self.status()
                if (self.host is not selected_host or self.scope != selected_scope
                        or self.host._closed or self.host.scope != selected_scope
                        or self._root_host is not None and selected_scope not in self._root_host.cognition_scopes):
                    raise XingshiAccessDenied("xingshi.notice_scope_changed")
                now = self.host.now()
                current = next((row for row in self._rows() if row["notice_id"] == due["notice_id"]), None)
                if (current is None or current["state"] != "pending"
                        or current["available_at_unix_ms"] > now or current["attempts"] >= NOTICE_MAX_ATTEMPTS):
                    return self.status()
                if (current["workspace_id"] != selected_scope.workspace_id
                        or current["notice_json"] != due["notice_json"] or current["attempts"] != due["attempts"]):
                    raise XingshiIntegrityError("xingshi.notice_checkpoint_changed")
                with business._transaction(self.scope, "notice_attempt") as db:
                    if db.execute("UPDATE mobile_xingshi_notices SET attempts=attempts+1,updated_at_unix_ms=? WHERE notice_id=? AND workspace_id=? AND state='pending' AND attempts=?",
                            (now, due["notice_id"], self.scope.workspace_id, due["attempts"])).rowcount != 1:
                        raise XingshiIntegrityError("xingshi.notice_checkpoint_changed")
                attempts = due["attempts"] + 1
                try:
                    receipt = self.submit_connector_event(_notice_from_json(due["notice_json"]))
                    if (receipt.get("accepted") is not True or receipt.get("notice_id") != due["notice_id"]
                            or not isinstance(receipt.get("notification_run_id"), str)
                            or not receipt["notification_run_id"]):
                        raise XingshiIntegrityError("beichen.xingshi.notice_delivery_unconfirmed")
                except Exception as error:
                    from mobile_formal_coordinator import _code
                    detail = error.args[0] if error.args else None
                    code = detail if isinstance(detail, str) and re.fullmatch(r"[a-z][a-z0-9_.]{1,160}", detail) else _code(error)
                    with business._transaction(self.scope, "notice_delivery_failed") as db:
                        db.execute("UPDATE mobile_xingshi_notices SET state=?,available_at_unix_ms=?,error_code=?,updated_at_unix_ms=? WHERE notice_id=? AND state='pending' AND attempts=?",
                            ("exhausted" if attempts >= NOTICE_MAX_ATTEMPTS else "pending",
                             now + NOTICE_RETRY_MS, code, self.host.now(), due["notice_id"], attempts))
                    self._reason = code
                else:
                    with business._transaction(self.scope, "notice_delivery_accepted") as db:
                        if db.execute("UPDATE mobile_xingshi_notices SET state='accepted',notification_run_id=?,error_code=NULL,updated_at_unix_ms=? WHERE notice_id=? AND workspace_id=? AND state='pending' AND attempts=?",
                                (receipt["notification_run_id"], self.host.now(), due["notice_id"],
                                 self.scope.workspace_id, attempts)).rowcount != 1:
                            raise XingshiIntegrityError("xingshi.notice_checkpoint_changed")
                    self._reason = None
                return self.status()
            finally:
                self._candidate_active = False

    def active_count(self):
        return 0 if self._closed else int(self._candidate_active)

    def next_due_at_millis(self):
        with self._lock:
            if self._blocked:
                return None
            return min((row["available_at_unix_ms"] for row in self._rows()
                if row["state"] == "pending"), default=None)

    def status(self):
        with self._lock:
            rows = self._rows()
            return {"reason_code": self._reason, "native_blocked": self._blocked,
                "pending_count": sum(row["state"] == "pending" for row in rows),
                "accepted_count": sum(row["state"] == "accepted" for row in rows),
                "exhausted_count": sum(row["state"] == "exhausted" for row in rows),
                "records": [{key: row[key] for key in ("notice_id", "state", "attempts",
                    "notification_run_id", "error_code")} for row in rows[:25]]}

    def stop(self):
        with self._lock:
            self._closed = True
            self._candidate_active = False


def install_mobile_xingshi_notices(owner):
    host = owner.formal_host
    if host is None:
        return None
    if getattr(owner, "formal_notices", None) is not None:
        return owner.formal_notices
    delivery = MobileXingshiNotices(host, execution_admission=owner._formal_automatic_admission,
        request_tick=lambda: owner.automatic_tasks.signal() if owner.automatic_tasks is not None else None)
    owner.formal_notices = host._formal_notices = delivery
    processor = host.app.processor
    original_silent = processor._is_silent_event
    processor._is_silent_event = lambda context: (
        False if delivery.is_registered_event(context.trigger_event) else original_silent(context))
    original_ingress = host.app.runtime._degraded_ingress_predicate
    if original_ingress is not None:
        host.app.runtime._degraded_ingress_predicate = lambda event: (
            delivery.is_registered_event(event) or original_ingress(event))
    return delivery
