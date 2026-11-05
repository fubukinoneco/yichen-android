"""SQLite adaptation of yichen-jobs queue.rs and yichen-contracts job.rs.

This owns durable queue transitions, not an executor, scheduler or model calls.
SQLite BEGIN IMMEDIATE replaces PostgreSQL row/advisory locks for short writes.
Business commits must use assert_fence on the SAME database transaction.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from xingshi_contracts import (
    AuthenticatedXingshiScope, MAX_I64, MAX_U64, XingshiAccessDenied,
    XingshiAccessPort, XingshiError,
)
from xingshi_sqlite import XingshiSqliteDatabase


class XingshiJobQueueError(XingshiError):
    """Original JobQueueErrorKind, with a payload-free Android error code."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.code = "xingshi.jobs." + kind
        super().__init__()


def _identifier(value: str) -> str:
    if not value or len(value) > 128 or not value.isascii() or any(c in " \t\n\r\v\f" for c in value):
        raise ValueError("invalid identifier")
    return value


def _namespace(value: str) -> str:
    _identifier(value)
    if re.fullmatch(r"[a-z0-9_]+(?:\.[a-z0-9_]+)+", value) is None:
        raise ValueError("invalid namespace")
    return value


Identifier = Annotated[str, AfterValidator(_identifier)]
Namespace = Annotated[str, AfterValidator(_namespace)]
U32 = Annotated[int, Field(ge=0, le=(1 << 32) - 1)]
U64 = Annotated[int, Field(ge=0, le=MAX_U64)]


class _JsonModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


class _JobModel(_JsonModel):
    model_config = ConfigDict(strict=True, extra="forbid")


def _hex_id(value: str, length: int) -> None:
    if re.fullmatch(r"[0-9a-f]{" + str(length) + "}", value) is None or set(value) == {"0"}:
        raise ValueError("invalid trace identifier")


class _Trace(_JsonModel):
    trace_id: str
    span_id: str
    parent_span_id: str | None = None

    @model_validator(mode="after")
    def consistency(self) -> _Trace:
        _hex_id(self.trace_id, 32)
        _hex_id(self.span_id, 16)
        if self.parent_span_id is not None:
            _hex_id(self.parent_span_id, 16)
        return self


class _Progress(_JsonModel):
    completed_units: U64
    total_units: U64 | None = None
    message_key: Namespace | None = None

    @model_validator(mode="after")
    def consistency(self) -> _Progress:
        if self.total_units is not None and self.completed_units > self.total_units:
            raise ValueError("completed units exceed total")
        return self


class _FieldError(_JsonModel):
    path: str = Field(min_length=1)
    code: Namespace
    message_key: Namespace


class _Error(_JsonModel):
    code: Namespace
    category: Literal["validation", "authentication", "authorization", "not_found", "conflict",
                      "rate_limited", "temporarily_unavailable", "dependency_unavailable", "integrity", "internal"]
    message_key: Namespace
    safe_params: dict[str, str | int | bool] = Field(default_factory=dict)
    retryability: Literal["never", "manual", "automatic", "after_condition"]
    severity: Literal["info", "warning", "error", "fatal"]
    trace_id: str
    field_errors: list[_FieldError] = Field(default_factory=list)
    current_revision: U64 | None = None
    conflict_summary: dict[str, str | int | bool] = Field(default_factory=dict)
    suggested_actions: list[Namespace] = Field(default_factory=list)
    cause_code: Identifier | None = None

    @model_validator(mode="after")
    def consistency(self) -> _Error:
        _hex_id(self.trace_id, 32)
        if self.message_key != "error." + self.code:
            raise ValueError("error message key mismatch")
        automatic = {"rate_limited", "temporarily_unavailable", "dependency_unavailable"}
        conditional = automatic | {"authentication", "conflict"}
        if (self.retryability == "automatic" and self.category not in automatic
                or self.retryability == "after_condition" and self.category not in conditional):
            raise ValueError("retry category mismatch")
        forbidden = {"absolute_path", "body", "content", "draft", "file_path", "passphrase",
                     "password", "private_key", "raw", "secret", "text", "token"}
        for summary in (self.safe_params, self.conflict_summary):
            if len(summary) > 16:
                raise ValueError("summary limit")
            for key, value in summary.items():
                if re.fullmatch(r"[a-z0-9_]{1,64}", key) is None or key in forbidden:
                    raise ValueError("unsafe summary key")
                if (type(value) is str and len(value.encode("utf-8")) > 256
                        or type(value) is int and not -(1 << 63) <= value <= MAX_I64):
                    raise ValueError("unsafe summary value")
        if (self.field_errors and self.category != "validation"
                or len(self.field_errors) > 16 or len(self.suggested_actions) > 8
                or (self.current_revision is not None or self.conflict_summary) and self.category != "conflict"):
            raise ValueError("error details mismatch")
        return self


class _Step(_JobModel):
    step_id: Identifier
    operation: Namespace
    state: Literal["pending", "running", "paused", "succeeded", "failed", "cancelled", "interrupted", "skipped"]
    replay_policy: Literal["idempotent", "checkpointed", "non_replayable"]
    checkpoint_ref: Identifier | None = None
    attempt: U32
    max_attempts: U32
    progress: _Progress
    error: _Error | None = None
    started_at_unix_ms: U64 | None = None
    finished_at_unix_ms: U64 | None = None

    @model_validator(mode="after")
    def consistency(self) -> _Step:
        if self.max_attempts == 0 or self.attempt > self.max_attempts:
            raise ValueError("attempt budget")
        if (self.replay_policy == "checkpointed" and self.state in {"running", "interrupted"}
                and self.checkpoint_ref is None):
            raise ValueError("active checkpoint missing")
        terminal = self.state in {"succeeded", "failed", "cancelled", "skipped"}
        if (terminal != (self.finished_at_unix_ms is not None)
                or self.state in {"running", "paused"} and self.started_at_unix_ms is None
                or (self.state == "failed") != (self.error is not None)):
            raise ValueError("step state mismatch")
        return self


class _Cancellation(_JobModel):
    requested_by: Identifier
    requested_at_unix_ms: U64 = Field(gt=0)
    reason_key: Namespace | None = None


class _Job(_JobModel):
    trace: _Trace
    job_id: Identifier
    job_type: Namespace
    workspace_id: Identifier
    created_by: Identifier
    state: Literal["created", "queued", "running", "pause_requested", "paused", "cancel_requested",
                   "cancelled", "succeeded", "failed", "interrupted"]
    steps: list[_Step] = Field(min_length=1, max_length=256)
    current_step_id: Identifier | None = None
    progress: _Progress
    cancellation: _Cancellation | None = None
    error: _Error | None = None
    created_at_unix_ms: U64 = Field(gt=0)
    updated_at_unix_ms: U64
    revision: U64 = Field(gt=0)

    @model_validator(mode="after")
    def consistency(self) -> _Job:
        ids = [step.step_id for step in self.steps]
        if ids != sorted(set(ids)) or self.updated_at_unix_ms < self.created_at_unix_ms:
            raise ValueError("job order or timestamp mismatch")
        for error in [self.error, *(step.error for step in self.steps)]:
            if error is not None and error.trace_id != self.trace.trace_id:
                raise ValueError("job error trace mismatch")
        current = next((step for step in self.steps if step.step_id == self.current_step_id), None)
        active = sum(step.state in {"running", "paused", "interrupted"} for step in self.steps)
        cancellation_required = self.state in {"cancel_requested", "cancelled"}
        cancellation_forbidden = self.state != "interrupted" and not cancellation_required
        current_state = {"running": "running", "pause_requested": "running", "cancel_requested": "running",
                         "paused": "paused", "interrupted": "interrupted"}.get(self.state)
        if (cancellation_required and self.cancellation is None
                or cancellation_forbidden and self.cancellation is not None
                or (self.state == "failed") != (self.error is not None)
                or active > 1
                or (current_state is not None and (current is None or current.state != current_state))
                or (current_state is None and current is not None)
                or (self.current_step_id is not None) != (current_state is not None)
                or self.state == "succeeded" and any(step.state not in {"succeeded", "skipped"} for step in self.steps)):
            raise ValueError("job state mismatch")
        return self


class _Limits(_JobModel):
    max_concurrent: int = Field(ge=1, le=32)
    lease_duration_ms: int = Field(ge=1000, le=600000)


_STEP_OPERATIONS = {
    "preflight": "xingshi.formal.preflight", "source_manifest": "xingshi.formal.source_manifest",
    "daily_event": "xingshi.formal.daily_event",
    "daily_cognition_and_temporary_knowledge": "xingshi.formal.daily_cognition_and_temporary_knowledge",
    "daily_relationship_and_organization": "xingshi.formal.daily_relationship_and_organization",
    "weekly_journal_write": "xingshi.formal.weekly_journal_write",
    "monthly_journal_write": "xingshi.formal.monthly_journal_write",
    "yearly_journal_write": "xingshi.formal.yearly_journal_write",
    "contribution_commit": "xingshi.formal.commit", "backup": "xingshi.formal.backup",
    "finalize": "xingshi.formal.finalize",
}


class _Fence(_JobModel):
    job_id: Identifier
    worker_id: Identifier
    step_id: Identifier
    step_kind: str
    attempt: U32 = Field(gt=0)

    @model_validator(mode="after")
    def consistency(self) -> _Fence:
        if self.step_kind not in _STEP_OPERATIONS:
            raise ValueError("unsupported formal step")
        return self


def _model(model: type[_JsonModel], value: Any, kind: str = "invalid_record") -> _JsonModel:
    try:
        if not isinstance(value, dict):
            raise ValueError("JSON object required")
        return model.model_validate(value)
    except (ValidationError, UnicodeError, ValueError, TypeError):
        raise XingshiJobQueueError(kind) from None


def _dump(model: _JsonModel) -> dict[str, Any]:
    value = model.model_dump(mode="json")
    if isinstance(model, (_Trace, _Progress)):
        return {key: item for key, item in value.items() if item is not None}
    if isinstance(model, _Error):
        for key in ("safe_params", "field_errors", "current_revision", "conflict_summary", "suggested_actions", "cause_code"):
            if not value[key]:
                if key != "current_revision" or value[key] is None:
                    value.pop(key)
    if isinstance(model, _Step):
        value["progress"] = _dump(model.progress)
        if model.error is not None:
            value["error"] = _dump(model.error)
    if isinstance(model, _Job):
        value["trace"] = _dump(model.trace)
        value["progress"] = _dump(model.progress)
        value["steps"] = [_dump(step) for step in model.steps]
        if model.error is not None:
            value["error"] = _dump(model.error)
    return value


def _int(value: Any, *, minimum: int = 0, maximum: int = MAX_I64) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise XingshiJobQueueError("invalid_record")
    return value


def _id(value: Any) -> str:
    try:
        if not isinstance(value, str):
            raise ValueError("invalid identifier")
        return _identifier(value)
    except ValueError as exc:
        raise XingshiJobQueueError("invalid_record") from exc


def _state(job: dict[str, Any]) -> str:
    state = job["state"]
    if state in {"running", "pause_requested", "cancel_requested"}:
        return "running"
    if state not in {"queued", "paused", "cancelled", "succeeded", "failed"}:
        raise XingshiJobQueueError("storage_integrity")
    return state


def _touch(job: dict[str, Any], now: int) -> None:
    if job["revision"] >= MAX_I64:
        raise XingshiJobQueueError("storage_integrity")
    job["updated_at_unix_ms"] = now
    job["revision"] += 1


def _current(job: dict[str, Any]) -> dict[str, Any]:
    step = next((step for step in job["steps"] if step["step_id"] == job["current_step_id"]), None)
    if step is None:
        raise XingshiJobQueueError("storage_integrity")
    return step


def _cancel(job: dict[str, Any], now: int, *, active: bool) -> None:
    current = job["current_step_id"]
    if active and current is None:
        raise XingshiJobQueueError("storage_integrity")
    for step in job["steps"]:
        if active and step["step_id"] == current:
            step.update(state="cancelled", error=None, finished_at_unix_ms=now)
        elif step["state"] == "pending":
            step.update(state="skipped", finished_at_unix_ms=now)
    job.update(state="cancelled", current_step_id=None)
    _touch(job, now)


_DDL = (
    """CREATE TABLE xingshi_job_queue (
        job_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL
            REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        state TEXT NOT NULL CHECK(state IN ('queued','running','paused','cancelled','succeeded','failed')),
        record_json TEXT NOT NULL CHECK(json_valid(record_json) AND json_type(record_json)='object'),
        revision INTEGER NOT NULL CHECK(revision>0),
        available_at_unix_ms INTEGER NOT NULL CHECK(available_at_unix_ms>0),
        lease_owner TEXT, lease_expires_at_unix_ms INTEGER,
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>=created_at_unix_ms),
        CHECK((lease_owner IS NULL)=(lease_expires_at_unix_ms IS NULL)))""",
    "CREATE INDEX xingshi_job_queue_claim_idx ON xingshi_job_queue(workspace_id,state,available_at_unix_ms,created_at_unix_ms,job_id)",
    "CREATE INDEX xingshi_job_queue_lease_idx ON xingshi_job_queue(lease_expires_at_unix_ms) WHERE lease_owner IS NOT NULL",
)


class XingshiJobQueue:
    """Authenticated durable queue; every call rechecks the live native session."""

    def __init__(self, database: XingshiSqliteDatabase, *, access_port: XingshiAccessPort) -> None:
        self.database = database
        self._access = access_port
        database.initialize_schema("xingshi.jobs", 1, _DDL)

    def _authorize(self, scope: AuthenticatedXingshiScope, action: str) -> None:
        if not isinstance(scope, AuthenticatedXingshiScope) or self._access is None:
            raise XingshiAccessDenied()
        scope.validate()
        self._access.authorize(scope, action="xingshi.jobs." + action)

    @contextmanager
    def _authenticated_operation(self) -> Iterator[None]:
        guard = getattr(self._access, "authenticated_operation", None)
        with guard() if callable(guard) else nullcontext():
            yield

    @staticmethod
    def _binding(connection: sqlite3.Connection, scope: AuthenticatedXingshiScope) -> None:
        row = connection.execute("SELECT person_id,source_scope_id FROM formal_memory_source_bindings WHERE workspace_id=?",
                                 (scope.workspace_id,)).fetchone()
        if row is None or row["person_id"] != scope.person_id or row["source_scope_id"] != scope.source_scope_id:
            raise XingshiAccessDenied("xingshi.formal.source_scope_mismatch")

    @contextmanager
    def _transaction(self, scope: AuthenticatedXingshiScope, action: str,
                     *, write: bool = True) -> Iterator[sqlite3.Connection]:
        # Native identity guards must precede SQLite, including commit authorization.
        with self._authenticated_operation():
            self._authorize(scope, action)
            try:
                with self.database.transaction(write=write) as connection:
                    self._binding(connection, scope)
                    yield connection
                    self._authorize(scope, action)
                    self._binding(connection, scope)
            except sqlite3.Error as exc:
                raise XingshiJobQueueError("storage_unavailable") from exc

    @staticmethod
    def _parse(row: sqlite3.Row) -> dict[str, Any]:
        try:
            job = _dump(_model(_Job, json.loads(row["record_json"]), "storage_integrity"))
        except (json.JSONDecodeError, UnicodeError, TypeError) as exc:
            raise XingshiJobQueueError("storage_integrity") from exc
        if (job["job_id"] != row["job_id"] or job["workspace_id"] != row["workspace_id"]
                or job["revision"] != row["revision"] or _state(job) != row["state"]
                or job["created_at_unix_ms"] != row["created_at_unix_ms"]
                or job["updated_at_unix_ms"] != row["updated_at_unix_ms"]
                or (row["lease_owner"] is None) != (row["lease_expires_at_unix_ms"] is None)
                or (row["state"] == "running") != (row["lease_owner"] is not None)):
            raise XingshiJobQueueError("storage_integrity")
        return job

    @staticmethod
    def _load(connection: sqlite3.Connection, scope: AuthenticatedXingshiScope,
              job_id: str, *, missing_kind: str = "invalid_record") -> tuple[dict[str, Any], sqlite3.Row]:
        row = connection.execute("SELECT * FROM xingshi_job_queue WHERE workspace_id=? AND job_id=?",
                                 (scope.workspace_id, _id(job_id))).fetchone()
        if row is None:
            raise XingshiJobQueueError(missing_kind)
        return XingshiJobQueue._parse(row), row

    @staticmethod
    def _revision(row: sqlite3.Row, expected: int) -> None:
        if row["revision"] != _int(expected):
            raise XingshiJobQueueError("revision_conflict")

    @staticmethod
    def _owned(connection: sqlite3.Connection, scope: AuthenticatedXingshiScope,
               job_id: str, worker_id: str, now: int) -> tuple[dict[str, Any], sqlite3.Row]:
        _id(worker_id)
        _int(now)
        job, row = XingshiJobQueue._load(connection, scope, job_id, missing_kind="lease_rejected")
        if row["state"] != "running" or row["lease_owner"] != worker_id or row["lease_expires_at_unix_ms"] <= now:
            raise XingshiJobQueueError("lease_rejected")
        return job, row

    @staticmethod
    def _expires(now: int, duration: int) -> int:
        _int(now)
        _int(duration, minimum=1000, maximum=600000)
        return _int(now + duration)

    @staticmethod
    def _database_now(connection: sqlite3.Connection) -> int:
        return connection.execute("SELECT CAST(strftime('%s','now') AS INTEGER)*1000 + CAST(substr(strftime('%f','now'),4,3) AS INTEGER)").fetchone()[0]

    @staticmethod
    def _save(connection: sqlite3.Connection, row: sqlite3.Row, job: dict[str, Any],
              available: int, *, lease: tuple[str, int] | None = None, keep_lease: bool = False) -> None:
        job = _dump(_model(_Job, job, "storage_integrity"))
        for name in ("revision", "created_at_unix_ms", "updated_at_unix_ms"):
            _int(job[name])
        _int(available, minimum=1)
        owner, expires = ((row["lease_owner"], row["lease_expires_at_unix_ms"]) if keep_lease
                          else lease if lease is not None else (None, None))
        updated = connection.execute(
            """UPDATE xingshi_job_queue SET state=?,record_json=?,revision=?,available_at_unix_ms=?,
            lease_owner=?,lease_expires_at_unix_ms=?,updated_at_unix_ms=?
            WHERE workspace_id=? AND job_id=? AND revision=? AND state=?""",
            (_state(job), json.dumps(job, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
             job["revision"], available, owner, expires, job["updated_at_unix_ms"],
             row["workspace_id"], row["job_id"], row["revision"], row["state"]),
        ).rowcount
        if updated != 1:
            raise XingshiJobQueueError("revision_conflict")

    def enqueue(self, scope: AuthenticatedXingshiScope, record: dict[str, Any], now_unix_ms: int) -> dict[str, Any]:
        with self._transaction(scope, "enqueue") as connection:
            job = _dump(_model(_Job, record))
            _int(now_unix_ms, minimum=1)
            if job["workspace_id"] != scope.workspace_id:
                raise XingshiAccessDenied("xingshi.formal.source_scope_mismatch")
            if job["state"] != "created" or job["current_step_id"] is not None:
                raise XingshiJobQueueError("invalid_record")
            job["state"] = "queued"
            _touch(job, now_unix_ms)
            job = _dump(_model(_Job, job))
            _int(job["created_at_unix_ms"], minimum=1)
            try:
                connection.execute("INSERT INTO xingshi_job_queue VALUES (?,?,?,?,?,?,NULL,NULL,?,?)",
                                   (job["job_id"], job["workspace_id"], "queued", json.dumps(job, ensure_ascii=False, separators=(",", ":")),
                                    job["revision"], now_unix_ms, job["created_at_unix_ms"], now_unix_ms))
            except sqlite3.IntegrityError as exc:
                if connection.execute("SELECT 1 FROM xingshi_job_queue WHERE job_id=?", (job["job_id"],)).fetchone():
                    raise XingshiJobQueueError("duplicate_job") from exc
                raise XingshiJobQueueError("storage_integrity") from exc
            return job

    def get(self, scope: AuthenticatedXingshiScope, job_id: str) -> dict[str, Any] | None:
        with self._transaction(scope, "get", write=False) as connection:
            row = connection.execute("SELECT * FROM xingshi_job_queue WHERE workspace_id=? AND job_id=?",
                                     (scope.workspace_id, _id(job_id))).fetchone()
            return self._parse(row) if row is not None else None

    def list(self, scope: AuthenticatedXingshiScope, limit: int) -> list[dict[str, Any]]:
        with self._transaction(scope, "list", write=False) as connection:
            _int(limit, minimum=1, maximum=500)
            rows = connection.execute("SELECT * FROM xingshi_job_queue WHERE workspace_id=? ORDER BY updated_at_unix_ms DESC,job_id LIMIT ?",
                                      (scope.workspace_id, limit)).fetchall()
            return [self._parse(row) for row in rows]

    def claim(self, scope: AuthenticatedXingshiScope, worker_id: str, now_unix_ms: int,
              limits: dict[str, Any] | None = None) -> dict[str, Any] | None:
        with self._authenticated_operation():
            self._authorize(scope, "claim")
            _id(worker_id)
            policy = _model(_Limits, {"max_concurrent": 1, "lease_duration_ms": 30000} if limits is None else limits)
            # Original claim first commits expiry recovery independently of candidate acquisition.
            self.recover_expired(scope, now_unix_ms)
            expires = self._expires(now_unix_ms, policy.lease_duration_ms)
            with self._transaction(scope, "claim") as connection:
                # The original cap is queue-wide, while claim/recovery rows remain authenticated-scope local.
                active = connection.execute("SELECT count(*) FROM xingshi_job_queue WHERE state='running' AND lease_expires_at_unix_ms>?",
                                            (now_unix_ms,)).fetchone()[0]
                if active >= policy.max_concurrent:
                    return None
                row = connection.execute("SELECT * FROM xingshi_job_queue WHERE workspace_id=? AND state='queued' AND available_at_unix_ms<=? ORDER BY available_at_unix_ms,created_at_unix_ms,job_id LIMIT 1",
                                         (scope.workspace_id, now_unix_ms)).fetchone()
                if row is None:
                    return None
                job = self._parse(row)
                step = next((step for step in job["steps"] if step["state"] == "pending"), None)
                if step is None:
                    raise XingshiJobQueueError("storage_integrity")
                if step["started_at_unix_ms"] is None:
                    if step["attempt"] >= step["max_attempts"]:
                        raise XingshiJobQueueError("storage_integrity")
                    step["attempt"] += 1
                    step["started_at_unix_ms"] = now_unix_ms
                step["state"] = "running"
                job.update(state="running", current_step_id=step["step_id"])
                _touch(job, now_unix_ms)
                self._save(connection, row, job, row["available_at_unix_ms"], lease=(worker_id, expires))
                return {"worker_id": worker_id, "lease_expires_at_unix_ms": expires, "job": job}

    def renew_lease(self, scope: AuthenticatedXingshiScope, job_id: str, worker_id: str,
                    expected_revision: int, now_unix_ms: int, lease_duration_ms: int) -> int:
        with self._transaction(scope, "renew_lease") as connection:
            expires = self._expires(now_unix_ms, lease_duration_ms)
            _, row = self._owned(connection, scope, job_id, worker_id, now_unix_ms)
            if row["revision"] != _int(expected_revision):
                raise XingshiJobQueueError("lease_rejected")
            updated = connection.execute("UPDATE xingshi_job_queue SET lease_expires_at_unix_ms=? WHERE workspace_id=? AND job_id=? AND revision=? AND lease_owner=? AND state='running' AND lease_expires_at_unix_ms>?",
                                         (expires, scope.workspace_id, job_id, expected_revision, worker_id, now_unix_ms)).rowcount
            if updated != 1:
                raise XingshiJobQueueError("lease_rejected")
            return expires

    def heartbeat_lease(self, scope: AuthenticatedXingshiScope, job_id: str, worker_id: str,
                        now_unix_ms: int, lease_duration_ms: int) -> int:
        with self._transaction(scope, "heartbeat_lease") as connection:
            expires = self._expires(now_unix_ms, lease_duration_ms)
            self._owned(connection, scope, job_id, worker_id, now_unix_ms)
            updated = connection.execute("UPDATE xingshi_job_queue SET lease_expires_at_unix_ms=? WHERE workspace_id=? AND job_id=? AND lease_owner=? AND state='running' AND lease_expires_at_unix_ms>?",
                                         (expires, scope.workspace_id, job_id, worker_id, now_unix_ms)).rowcount
            if updated != 1:
                raise XingshiJobQueueError("lease_rejected")
            return expires

    def assert_owned_lease(self, scope: AuthenticatedXingshiScope, job_id: str, worker_id: str,
                           now_unix_ms: int) -> None:
        with self._transaction(scope, "assert_owned_lease", write=False) as connection:
            self._owned(connection, scope, job_id, worker_id, now_unix_ms)

    def assert_owned_step_lease(self, scope: AuthenticatedXingshiScope, job_id: str, worker_id: str,
                                step_id: str, attempt: int, now_unix_ms: int) -> None:
        with self._transaction(scope, "assert_owned_step_lease", write=False) as connection:
            _int(now_unix_ms)
            job, _ = self._owned(connection, scope, job_id, worker_id, max(now_unix_ms, self._database_now(connection)))
            step = _current(job)
            if (job["state"] != "running" or not step_id or type(attempt) is not int or attempt == 0
                    or step["step_id"] != step_id or step["state"] != "running" or step["attempt"] != attempt):
                raise XingshiJobQueueError("lease_rejected")

    def assert_fence(self, connection: sqlite3.Connection, scope: AuthenticatedXingshiScope,
                     fence: dict[str, Any], now_unix_ms: int) -> dict[str, Any]:
        """Validate a FormalExecutionLeaseFence without opening a nested transaction.

        If the access port exposes authenticated_operation(), the caller MUST
        enter that guard BEFORE database.transaction(). This method never takes
        a new identity guard while SQLite is already held; authorize is reentrant
        under the caller's existing native identity guard.
        The run owner must also match returned job_id/workspace_id/job_type to its
        FormalRunRecord and invoke its own live authorization before committing.
        """
        self._authorize(scope, "assert_fence")
        if connection is not self.database._connection or not connection.in_transaction:
            raise XingshiJobQueueError("invalid_transition")
        self._binding(connection, scope)
        policy = _model(_Fence, fence, "lease_rejected")
        _int(now_unix_ms)
        job, _ = self._owned(connection, scope, policy.job_id, policy.worker_id,
                             max(now_unix_ms, self._database_now(connection)))
        step = _current(job)
        if (job["state"] != "running" or not job["job_type"].startswith("xingshi.formal.")
                or step["step_id"] != policy.step_id or step["state"] != "running"
                or step["operation"] != _STEP_OPERATIONS[policy.step_kind] or step["attempt"] != policy.attempt):
            raise XingshiJobQueueError("lease_rejected")
        self._authorize(scope, "assert_fence")
        self._binding(connection, scope)
        return job

    def request_pause(self, scope: AuthenticatedXingshiScope, job_id: str,
                      expected_revision: int, now_unix_ms: int) -> dict[str, Any]:
        with self._transaction(scope, "request_pause") as connection:
            _int(now_unix_ms, minimum=1)
            job, row = self._load(connection, scope, job_id)
            self._revision(row, expected_revision)
            if job["state"] != "running":
                raise XingshiJobQueueError("invalid_transition")
            job["state"] = "pause_requested"
            _touch(job, now_unix_ms)
            self._save(connection, row, job, now_unix_ms, keep_lease=True)
            return job

    pause = request_pause
    renew = renew_lease
    heartbeat = heartbeat_lease

    def resume(self, scope: AuthenticatedXingshiScope, job_id: str,
               expected_revision: int, now_unix_ms: int) -> dict[str, Any]:
        with self._transaction(scope, "resume") as connection:
            _int(now_unix_ms, minimum=1)
            job, row = self._load(connection, scope, job_id)
            self._revision(row, expected_revision)
            if job["state"] != "paused":
                raise XingshiJobQueueError("invalid_transition")
            _current(job)["state"] = "pending"
            job.update(state="queued", current_step_id=None)
            _touch(job, now_unix_ms)
            self._save(connection, row, job, now_unix_ms)
            return job

    def request_cancel(self, scope: AuthenticatedXingshiScope, job_id: str, expected_revision: int,
                       cancellation: dict[str, Any], now_unix_ms: int) -> dict[str, Any]:
        with self._transaction(scope, "request_cancel") as connection:
            _int(now_unix_ms, minimum=1)
            cancellation = _dump(_model(_Cancellation, cancellation))
            job, row = self._load(connection, scope, job_id)
            self._revision(row, expected_revision)
            job["cancellation"] = cancellation
            if job["state"] == "queued":
                _cancel(job, now_unix_ms, active=False)
            elif job["state"] in {"running", "pause_requested"}:
                job["state"] = "cancel_requested"
                _touch(job, now_unix_ms)
            elif job["state"] == "paused":
                _cancel(job, now_unix_ms, active=True)
            else:
                raise XingshiJobQueueError("invalid_transition")
            self._save(connection, row, job, now_unix_ms, keep_lease=job["state"] == "cancel_requested")
            return job

    def safe_point(self, scope: AuthenticatedXingshiScope, job_id: str, worker_id: str,
                   now_unix_ms: int, lease_duration_ms: int, progress: dict[str, Any],
                   checkpoint_ref: str | None = None) -> dict[str, Any]:
        with self._transaction(scope, "safe_point") as connection:
            progress = _dump(_model(_Progress, progress))
            expires = self._expires(now_unix_ms, lease_duration_ms)
            job, row = self._owned(connection, scope, job_id, worker_id, now_unix_ms)
            step = _current(job)
            if checkpoint_ref is not None:
                _id(checkpoint_ref)
                if step["replay_policy"] != "checkpointed":
                    raise XingshiJobQueueError("invalid_record")
                step["checkpoint_ref"] = checkpoint_ref
            step["progress"] = progress.copy()
            job["progress"] = progress
            lease = None
            if job["state"] == "running":
                lease = (worker_id, expires)
                _touch(job, now_unix_ms)
            elif job["state"] == "pause_requested":
                step["state"] = "paused"
                job["state"] = "paused"
                _touch(job, now_unix_ms)
            elif job["state"] == "cancel_requested":
                _cancel(job, now_unix_ms, active=True)
            else:
                raise XingshiJobQueueError("storage_integrity")
            self._save(connection, row, job, now_unix_ms, lease=lease)
            return job

    def complete_step(self, scope: AuthenticatedXingshiScope, job_id: str, worker_id: str,
                      now_unix_ms: int, progress: dict[str, Any]) -> dict[str, Any]:
        with self._transaction(scope, "complete_step") as connection:
            progress = _dump(_model(_Progress, progress))
            job, row = self._owned(connection, scope, job_id, worker_id, now_unix_ms)
            _current(job).update(state="succeeded", progress=progress.copy(), finished_at_unix_ms=now_unix_ms)
            job.update(progress=progress, current_step_id=None, cancellation=None,
                       state="queued" if any(step["state"] == "pending" for step in job["steps"]) else "succeeded")
            _touch(job, now_unix_ms)
            self._save(connection, row, job, now_unix_ms)
            return job

    def fail_step(self, scope: AuthenticatedXingshiScope, job_id: str, worker_id: str,
                  now_unix_ms: int, error: dict[str, Any], retry_at_unix_ms: int | None = None) -> dict[str, Any]:
        with self._transaction(scope, "fail_step") as connection:
            return self._fail_step(connection, scope, job_id, worker_id, now_unix_ms, error, retry_at_unix_ms)

    def _fail_step(self, connection, scope, job_id, worker_id, now_unix_ms, error, retry_at_unix_ms=None):
        """The same queue transition inside an owning checkpoint transaction."""
        error = _dump(_model(_Error, error))
        job, row = self._owned(connection, scope, job_id, worker_id, now_unix_ms)
        if error["trace_id"] != job["trace"]["trace_id"]:
            raise XingshiJobQueueError("invalid_record")
        if retry_at_unix_ms is not None:
            _int(retry_at_unix_ms)
        available = now_unix_ms
        step = _current(job)
        if job["state"] == "cancel_requested":
            _cancel(job, now_unix_ms, active=True)
        elif (retry_at_unix_ms is not None and error["retryability"] == "automatic"
              and step["replay_policy"] != "non_replayable" and step["attempt"] < step["max_attempts"]):
            step.update(state="pending", started_at_unix_ms=None)
            job.update(state="queued", current_step_id=None)
            available = retry_at_unix_ms
            _touch(job, now_unix_ms)
        else:
            step.update(state="failed", error=error.copy(), finished_at_unix_ms=now_unix_ms)
            job.update(state="failed", current_step_id=None, error=error)
            _touch(job, now_unix_ms)
        self._save(connection, row, job, available)
        return job

    def retry_failed_xingshi_formal(self, scope: AuthenticatedXingshiScope, job_id: str,
                                   expected_revision: int, now_unix_ms: int) -> dict[str, Any]:
        with self._transaction(scope, "retry_failed_xingshi_formal") as connection:
            return self._retry_failed_xingshi_formal(connection, scope, job_id, expected_revision, now_unix_ms)

    def _retry_failed_xingshi_formal(self, connection, scope, job_id, expected_revision, now_unix_ms):
        """Also used inside the coordinator's atomic queue/checkpoint transaction."""
        _int(now_unix_ms, minimum=1)
        job, row = self._load(connection, scope, job_id)
        self._revision(row, expected_revision)
        if (job["state"] != "failed" or not job["job_type"].startswith("xingshi.formal.")
                or job["current_step_id"] is not None or job["error"] is None
                or job["error"]["retryability"] not in {"automatic", "manual", "after_condition"}):
            raise XingshiJobQueueError("invalid_transition")
        failed = [step for step in job["steps"] if step["state"] == "failed"]
        if len(failed) != 1:
            raise XingshiJobQueueError("storage_integrity")
        step = failed[0]
        if (step["replay_policy"] == "non_replayable" or step["attempt"] >= 100
                or step["replay_policy"] == "checkpointed" and step["checkpoint_ref"] is None):
            raise XingshiJobQueueError("invalid_transition")
        step.update(max_attempts=max(step["max_attempts"], step["attempt"] + 1), state="pending",
                    error=None, started_at_unix_ms=None, finished_at_unix_ms=None)
        job.update(state="queued", error=None)
        _touch(job, now_unix_ms)
        self._save(connection, row, job, now_unix_ms)
        return job

    def recover_startup(self, scope: AuthenticatedXingshiScope, now_unix_ms: int) -> dict[str, int]:
        """Call only after previous workers have stopped, as in original startup recovery."""
        with self._transaction(scope, "recover_startup") as connection:
            return self._recover(connection, scope, now_unix_ms, all_running=True)

    def cancel_cold_start(self, scope: AuthenticatedXingshiScope, job_id: str,
                          expected_revision: int, now_unix_ms: int, *, startup) -> dict[str, Any]:
        """Terminate old local work without adopting or impersonating its lease."""
        from mobile_cold_start import require_cold_start_permit, ABANDONED_REASON

        require_cold_start_permit(startup, scope, self.database)
        with self._transaction(scope, "cancel_cold_start") as connection:
            require_cold_start_permit(startup, scope, self.database)
            now = _int(now_unix_ms, minimum=1)
            job, row = self._load(connection, scope, job_id)
            self._revision(row, expected_revision)
            if now < job["updated_at_unix_ms"]:
                raise XingshiJobQueueError("cold_start_clock_changed")
            if job["created_by"] != scope.person_id:
                raise XingshiAccessDenied("xingshi.jobs.cold_start_owner_mismatch")
            if job["state"] in {"cancelled", "succeeded", "failed"}:
                return job
            job["cancellation"] = _dump(_model(_Cancellation, {
                "requested_by": scope.person_id, "requested_at_unix_ms": now,
                "reason_key": ABANDONED_REASON,
            }))
            _cancel(job, now, active=job["current_step_id"] is not None)
            self._save(connection, row, job, now)
            require_cold_start_permit(startup, scope, self.database)
            return job

    def recover_expired(self, scope: AuthenticatedXingshiScope, now_unix_ms: int) -> dict[str, int]:
        """Expired pending cancellation fails closed until its owner defines reconciliation."""
        with self._transaction(scope, "recover_expired") as connection:
            return self._recover(connection, scope, now_unix_ms, all_running=False)

    def complete_finalized_cold_start(self, scope, run_id, expected_revision, now_unix_ms,
                                      *, startup, business):
        """End only stopped-process postprocessing, without adopting its lease."""
        from types import SimpleNamespace
        from core.beichen_hub.errors import HUB_STATE_DATABASE_FAILED
        from core.beichen_hub.state_store.config import RuntimeStateConfigStore
        from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
        from core.beichen_hub.state_store.response_outbox import SQLiteResponseOutboxRepository
        from core.beichen_hub.state_store.tool_execution_repository import SQLiteToolExecutionRepository
        from core.beichen_hub.xingshi_graph import formal_analysis as original
        from core.beichen_hub.xingshi_graph.codec import PayloadCodec
        from mobile_cold_start import require_cold_start_permit
        from mobile_formal_policy import historical_policy_record, historical_policy_record_in_transaction
        from mobile_formal_terminal_exit import _confirmed_outcome

        require_cold_start_permit(startup, scope, self.database)
        if business.database is not self.database or business.jobs is not self:
            raise XingshiAccessDenied("mobile.restart.formal_owner_mismatch")
        runtime_database = startup.owner._runtime_database
        if runtime_database is None:
            raise XingshiAccessDenied("mobile.restart.admission_mismatch")
        saved = historical_policy_record(business, scope, run_id)
        if (saved is None or saved.get("reflection_context") is None
                or saved.get("dispatch_state") != "terminal_acked"):
            raise XingshiJobQueueError("cold_start_core_unconfirmed")
        ticket = original.XingshiFormalJobRef.model_validate(saved["ticket"])
        codec = PayloadCodec(RuntimeStateConfigStore().load().compression_threshold_bytes,
            corrupted_code=HUB_STATE_DATABASE_FAILED, corrupted_message="Stored terminal execution is corrupted.")
        native = SQLiteRunRepository(runtime_database, codec).get(ticket.beichen_run_id)
        startup.owner.validate_record(native, business)
        binding = business.get_execution(scope, beichen_run_id=ticket.beichen_run_id)
        artifact_directory = self.database.path.parent / "formal_task_artifacts"
        if not artifact_directory.is_dir():
            raise XingshiJobQueueError("cold_start_core_unconfirmed")
        artifacts = original.XingshiFormalArtifactStore(artifact_directory)
        outbox = SQLiteResponseOutboxRepository(runtime_database, codec)
        proof_owner = SimpleNamespace(kernel=SimpleNamespace(artifacts=artifacts),
            host=SimpleNamespace(app=SimpleNamespace(runtime=SimpleNamespace(
                inspect_response=outbox.inspect, inspect_run_responses=outbox.inspect_run))))
        confirmed = _confirmed_outcome(proof_owner, binding, native, saved["ticket"],
            allow_success=True, require_ack=True)
        outcome = artifacts.load_outcome(ticket)
        if (confirmed["state"] != "succeeded" or binding["formal_run_id"] != run_id
                or outcome.get("output_ref") != saved["output_ref"]
                or outcome.get("output_sha256") != saved["output_sha256"]
                or SQLiteToolExecutionRepository(runtime_database, codec).release_blockers_for_runs((ticket.beichen_run_id,))):
            raise XingshiJobQueueError("cold_start_effects_unconfirmed")
        now = _int(now_unix_ms, minimum=1)
        with self._authenticated_operation():
            self._authorize(scope, "complete_finalized_cold_start")
            with business._transaction(scope, "cold_start_finalize") as connection:
                record = historical_policy_record_in_transaction(business, scope, connection, run_id)
                if record != saved:
                    raise XingshiJobQueueError("revision_conflict")
                run = business._run(connection, scope, run_id)
                job, row = self._load(connection, scope, run["job_id"])
                self._revision(row, expected_revision)
                receipt = business._run_receipt(connection, run_id)
                final = business._step(connection, run_id, "05-finalize")
                commit = business._step(connection, run_id, "04-commit")
                remaining = [step for step in job["steps"] if step["state"] != "succeeded"]
                if (job["created_by"] != scope.person_id or job["job_id"] != ticket.job_id
                        or job["job_type"] != "xingshi.formal." + run["task_kind"]
                        or run["task_kind"] != "daily_cognition_and_temporary_knowledge"
                        or run["status"] not in {"completed", "completed_noop"}
                        or job["state"] not in {"running", "queued", "failed"} or job.get("cancellation") is not None
                        or len(job["steps"]) != 5 or len(remaining) != 1 or remaining[0]["step_id"] != "05-finalize"
                        or remaining[0]["state"] not in {"running", "pending", "failed"} or remaining[0]["attempt"] < 1
                        or job["current_step_id"] != ("05-finalize" if job["state"] == "running" else None)
                        or receipt is None or receipt.get("run_id") != run_id or receipt["status"] != run["status"]
                        or final is None or final["status"] != "completed" or final["step_kind"] != "finalize"
                        or final["output_sha256"] != receipt["result_sha256"]
                        or final["output_artifact_ref"] != receipt["receipt_id"]
                        or commit is None or commit["status"] not in {"completed", "completed_noop"}
                        or commit["output_sha256"] != (record.get("commit") or {}).get("output_sha256")
                        or any(receipt["result"].get(key) != run[key] for key in (
                            "run_id", "task_kind", "period_key", "source_manifest_sha256"))
                        or now < job["updated_at_unix_ms"]):
                    raise XingshiJobQueueError("cold_start_core_unconfirmed")
                ended = record.get("postprocessing_end")
                if ended is not None and (ended.get("reason") not in {"user_cancel", "cold_start"}
                        or ended.get("run_receipt_id") != receipt["receipt_id"]
                        or ended.get("result_sha256") != receipt["result_sha256"]):
                    raise XingshiJobQueueError("cold_start_core_unconfirmed")
                ended = ended or {"reason": "cold_start", "ended_at_unix_ms": now,
                    "run_receipt_id": receipt["receipt_id"], "result_sha256": receipt["result_sha256"]}
                changed = dict(record, postprocessing_end=ended, failure_code=None, revision=record["revision"] + 1)
                if record["failure_code"] is not None:
                    changed["last_failure_code"] = record["failure_code"]
                table = "mobile_formal_automatic_invocations" if record.get("trigger_kind") == "scheduled" else "mobile_formal_manual_invocations"
                raw = json.dumps(changed, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                if len(raw.encode("utf-8")) > 4_194_304:
                    raise XingshiJobQueueError("storage_integrity")
                if connection.execute(f"UPDATE {table} SET record_json=?,revision=? WHERE workspace_id=? AND run_id=? AND revision=?",
                        (raw, changed["revision"], scope.workspace_id, run_id, record["revision"])).rowcount != 1:
                    raise XingshiJobQueueError("revision_conflict")
                progress = {"completed_units": 5, "total_units": 5, "message_key": None}
                remaining[0].update(state="succeeded", error=None, progress=progress.copy(), finished_at_unix_ms=now)
                job.update(state="succeeded", current_step_id=None, cancellation=None, error=None, progress=progress)
                _touch(job, now)
                self._save(connection, row, job, now)
                connection.execute("""CREATE TABLE IF NOT EXISTS mobile_cold_start_finalized_postprocessing (
                    workspace_id TEXT NOT NULL, run_id TEXT PRIMARY KEY REFERENCES formal_runs(run_id),
                    job_id TEXT NOT NULL, job_revision INTEGER NOT NULL, postprocessing_end_sha256 TEXT NOT NULL,
                    proof_json TEXT NOT NULL, proof_sha256 TEXT NOT NULL)""")
                proof = {"schema_version": 1, "workspace_id": scope.workspace_id, "run_id": run_id,
                    "job_id": job["job_id"], "job_revision": job["revision"],
                    "postprocessing_end_sha256": business._hash(ended),
                    "process_ref": startup.owner._process_ref, "terminal_confirmation": confirmed}
                connection.execute("INSERT INTO mobile_cold_start_finalized_postprocessing VALUES(?,?,?,?,?,?,?)",
                    (scope.workspace_id, run_id, job["job_id"], job["revision"], business._hash(ended),
                     json.dumps(proof, ensure_ascii=False, allow_nan=False, separators=(",", ":")), business._hash(proof)))
                self._authorize(scope, "complete_finalized_cold_start")
                require_cold_start_permit(startup, scope, self.database)
                return job

    def _recover(self, connection: sqlite3.Connection, scope: AuthenticatedXingshiScope,
                 now: int, *, all_running: bool, job_id: str | None = None) -> dict[str, int]:
        _int(now, minimum=1)
        predicate = "" if all_running else " AND lease_expires_at_unix_ms<=?"
        values = (scope.workspace_id,) if all_running else (scope.workspace_id, now)
        if job_id is not None:
            predicate += " AND job_id=?"
            values += (_id(job_id),)
        rows = connection.execute("SELECT * FROM xingshi_job_queue WHERE workspace_id=? AND state='running'" + predicate, values).fetchall()
        summary = {"inspected": 0, "requeued": 0, "failed": 0}
        for row in rows:
            summary["inspected"] += 1
            job = self._parse(row)
            step = _current(job)
            step.update(state="interrupted", finished_at_unix_ms=None, error=None)
            job["state"] = "interrupted"
            _touch(job, now)
            _model(_Job, job, "storage_integrity")
            resumable = (step["replay_policy"] == "idempotent"
                         or step["replay_policy"] == "checkpointed" and step["checkpoint_ref"] is not None)
            if resumable and step["attempt"] < step["max_attempts"]:
                step.update(state="pending", started_at_unix_ms=None)
                job.update(state="queued", current_step_id=None)
                summary["requeued"] += 1
            else:
                error = {"code": "job.interrupted_non_replayable", "category": "conflict",
                         "message_key": "error.job.interrupted_non_replayable", "retryability": "manual",
                         "severity": "warning", "trace_id": job["trace"]["trace_id"]}
                step.update(state="failed", finished_at_unix_ms=now, error=error.copy())
                job.update(state="failed", current_step_id=None, error=error)
                summary["failed"] += 1
            self._save(connection, row, job, now)
        return summary
