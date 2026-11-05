"""One bounded, query-only audit of original legacy history.

The SQLite graph is disposable query state, never a debt table or an authority.
Only the existing source/session and Workbench owners decide admission/release.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import time
import zlib

from pydantic import BaseModel
from mobile_sqlite_temp import PrivateSqliteTempUnavailable, is_android, require_android_sqlite_temp

from core.beichen_hub.agent_tasks.repository import SQLiteAgentTaskRepository
from core.beichen_hub.capabilities.disclosure_repository import CapabilityDisclosureRepository
from core.beichen_hub.capabilities.execution_evidence import (
    ToolEffectReceipt, ToolEffectStage, ToolExecutionCallerBinding, ToolResultDeliveryReceipt, build_safe_t0,
)
from core.beichen_hub.contracts import (
    AgentSession, CapabilityInvocationGrant, HubResponse, HubRunStatus, InboundEvent, OutboundIntent,
    ToolExecutionRequest, ToolExecutionResult,
)
from core.beichen_hub.contracts.schedule import ScheduledTask
from core.beichen_hub.state_store.logical_work_thread_repository import SQLiteLogicalWorkThreadRepository
from core.beichen_hub.state_store.response_outbox import response_content_hash
from core.beichen_hub.state_store.run_repository import SQLiteRunRepository
from core.beichen_hub.xingshi_graph.sqlite_database import sqlite_file_uri


MAX_ACTIVE = 4096
MAX_CACHE_ENTRIES = 128
MAX_CACHE_BYTES = 8 * 1024 * 1024
TABLES = ("runs", "inbound_events", "run_recovery_quarantine", "agent_sessions", "tool_executions",
    "response_outbox", "agent_tasks", "logical_work_threads", "logical_work_thread_runs",
    "logical_work_thread_outbox", "logical_work_thread_child_work", "logical_work_thread_terminal_proofs",
    "logical_work_thread_terminal_authorizations", "outbound_intents", "capability_invocation_grants", "scheduled_tasks")
WB_TABLES = ("workbench_bindings", "workbench_feedback_runs", "workbench_abandoned_bindings")


class InventoryUnavailable(RuntimeError):
    pass


class ScanBudget:
    """Cooperative resource bounds, not a historical row/product limit."""
    def __init__(self, *, seconds=20, row_bytes=8 * 1024 * 1024,
            decoded_bytes=1024 * 1024 * 1024, compressed_bytes=64 * 1024 * 1024, cancelled=None):
        self.deadline = time.monotonic() + seconds
        self.row_bytes, self.max_decoded, self.max_compressed = row_bytes, decoded_bytes, compressed_bytes
        self.cancelled = cancelled
        self.decoded = self.compressed = self.scanned = self.active = self.retained = 0
        self.payload_checks = self.codec_decodes = self.zlib_preflights = self.zlib_decodes = 0
        self.error = None

    def check(self):
        if self.error is not None:
            raise self.error
        if self.cancelled is not None and self.cancelled():
            self.error = InventoryUnavailable("inventory_cancelled")
        elif time.monotonic() >= self.deadline:
            self.error = InventoryUnavailable("inventory_deadline_exceeded")
        if self.error is not None:
            raise self.error

    def charge(self, decoded, compressed=0):
        self.check()
        self.decoded += decoded
        self.compressed += compressed
        if self.decoded > self.max_decoded or self.compressed > self.max_compressed:
            raise InventoryUnavailable("inventory_resource_exhausted")

    def candidate(self, retained=0):
        self.check()
        self.active += 1
        self.retained += retained
        if self.active > MAX_ACTIVE or self.retained > MAX_CACHE_BYTES:
            raise InventoryUnavailable("inventory_capacity_exceeded")

    def progress(self):
        try:
            self.check()
            return 0
        except InventoryUnavailable:
            return 1


def checked_payload(row, codec, prefix="payload", *, budget=None):
    names = ("payload", "payload_codec", "payload_sha256", "payload_bytes") if prefix == "payload" else (
        prefix + "_payload", prefix + "_codec", prefix + "_sha256", prefix + "_bytes")
    payload, kind, expected_hash, expected_bytes = (row[name] for name in names)
    payload = bytes(payload)
    if budget is not None:
        budget.check()
        budget.payload_checks += 1
        if type(expected_bytes) is not int or expected_bytes < 0 or expected_bytes > budget.row_bytes or len(payload) > budget.row_bytes:
            raise InventoryUnavailable("inventory_resource_exhausted")
        if kind == "json+zlib":
            budget.zlib_preflights += 1
            decoder, size = zlib.decompressobj(), 0
            for offset in range(0, len(payload), 65536):
                budget.check()
                output = decoder.decompress(payload[offset:offset + 65536], budget.row_bytes - size + 1)
                size += len(output)
                if size > budget.row_bytes or decoder.unconsumed_tail:
                    raise InventoryUnavailable("inventory_resource_exhausted")
            if not decoder.eof or decoder.unused_data:
                raise InventoryUnavailable("inventory_payload_corrupt")
            budget.charge(size * 3, len(payload) * 2)
        elif kind == "json":
            budget.charge(len(payload) * 2)
        else:
            raise InventoryUnavailable("inventory_payload_corrupt")
        budget.codec_decodes += 1
        budget.zlib_decodes += int(kind == "json+zlib")
    value = codec.decode(codec=kind, payload=payload, sha256=expected_hash)
    encoded = codec.encode(value)
    if encoded.sha256 != expected_hash or encoded.uncompressed_bytes != expected_bytes:
        raise InventoryUnavailable("inventory_payload_corrupt")
    if budget is not None:
        budget.check()
    return value


class _ReadPort:
    def __init__(self, connection):
        self.connection = connection

    def read_one(self, sql, parameters=()):
        return self.connection.execute(sql, parameters).fetchone()


class _DecodedCodec:
    """Feed the checked value through the original record/model decoder once."""
    def __init__(self, row, value):
        self.row, self.value = row, value

    def decode(self, *, codec, payload, sha256):
        if codec != self.row["payload_codec"] or payload != self.row["payload"] or sha256 != self.row["payload_sha256"]:
            raise InventoryUnavailable("inventory_payload_corrupt")
        return self.value


class _Lookup(Mapping):
    def __init__(self, reader, event=False):
        self.reader, self.event = reader, event

    def __getitem__(self, key):
        value = self.reader.event_run(key) if self.event else self.reader.record(key)
        if value is None:
            raise KeyError(key)
        return value

    def __iter__(self):
        raise TypeError("History lookups are point reads, not an in-memory history")

    def __len__(self):
        raise TypeError("History lookups do not materialize all keys")


def _private_temp():
    if is_android():
        try:
            return require_android_sqlite_temp()
        except PrivateSqliteTempUnavailable as error:
            raise InventoryUnavailable(str(error)) from error
    path = Path(tempfile.gettempdir()).resolve()
    if sys.platform == "win32":
        valid = path.is_relative_to(Path(__file__).resolve().parents[2])
    else:
        info = path.stat()
        valid = info.st_uid == os.getuid() and os.getuid() != 0 and not stat.S_IMODE(info.st_mode) & 0o077
    if not path.is_dir() or not valid:
        raise InventoryUnavailable("inventory_temp_storage_unverifiable")
    existing = os.environ.get("SQLITE_TMPDIR")
    if existing is not None and Path(existing).resolve() != path:
        raise InventoryUnavailable("inventory_temp_storage_unverifiable")
    os.environ.setdefault("SQLITE_TMPDIR", str(path))
    return path


def _retained_size(value, maximum):
    total, seen, iterators = 0, set(), [iter((value,))]
    while iterators:
        try:
            item = next(iterators[-1])
        except StopIteration:
            iterators.pop()
            continue
        if id(item) in seen:
            continue
        seen.add(id(item))
        total += sys.getsizeof(item)
        if total > maximum:
            return total
        if isinstance(item, BaseModel):
            iterators.append(iter((item.__dict__,)))
        elif isinstance(item, dict):
            iterators.append(iter(item.values()))
            iterators.append(iter(item.keys()))
        elif isinstance(item, (tuple, list, set, frozenset)):
            iterators.append(iter(item))
        elif is_dataclass(item) and not isinstance(item, type):
            iterators.append(map(lambda field, instance=item: getattr(instance, field.name), fields(item)))
    return total


class InventoryReader:
    def __init__(self, connection, repository, codec, *, budget, source_keys, admitted_runs, source_workspace_id):
        self.connection, self.repository, self.codec, self.budget = connection, repository, codec, budget
        self.source_keys, self.admitted_runs, self.source_workspace_id = frozenset(source_keys), frozenset(admitted_runs), source_workspace_id
        self.cache, self.cache_bytes, self.peak_bytes, self.peak_entries = OrderedDict(), 0, 0, 0
        self.error, self.has_workbench = None, False
        self._active_cursor = None
        self.records, self.event_runs = _Lookup(self), _Lookup(self, event=True)
        self._columns = {}
        self.started = time.monotonic()
        self.history_milliseconds = self.closure_milliseconds = self.closure_executions = 0
        self.record_reads = self.event_reads = self.root_index_reads = self.root_canonical_encodes = 0
        self.history_payload_checks = self.history_zlib_preflights = self.history_zlib_decodes = 0
        self.seed_calls = self.handoff_calls = self.owner_calls = 0

    def open(self, workbench_path):
        _private_temp()
        self.connection.execute("PRAGMA temp_store=FILE")
        self.connection.execute("PRAGMA cache_size=-2048")
        self.connection.execute("PRAGMA temp.cache_size=-2048")
        if self.connection.execute("PRAGMA temp_store").fetchone()[0] != 1:
            raise InventoryUnavailable("inventory_temp_storage_unverifiable")
        self.connection.set_progress_handler(self.budget.progress, 1000)
        self._indexes()
        if workbench_path is not None:
            self.connection.execute("ATTACH DATABASE ? AS legacy_wb", (sqlite_file_uri(workbench_path) + "?mode=ro",))
            self.has_workbench = True
        self.connection.create_function("legacy_seed", 5, self._udf(self._seed_value))
        self.connection.create_function("legacy_handoff", 4, self._udf(self._handoff_value))
        self.connection.create_function("legacy_wb_owner", 1, self._udf(self._wb_owner))

    def close(self):
        self.connection.set_progress_handler(None, 0)
        if self._active_cursor is not None:
            self._active_cursor.close()
            self._active_cursor = None
        for name, count in (("legacy_seed", 5), ("legacy_handoff", 4), ("legacy_wb_owner", 1)):
            self.connection.create_function(name, count, None)
        self.cache.clear()
        self.cache_bytes = 0

    def execute(self, sql, parameters=()):
        self.budget.check()
        try:
            return self.connection.execute(sql, parameters)
        except sqlite3.Error as error:
            if self.error is not None:
                raise self.error from error
            self.budget.check()
            if getattr(error, "sqlite_errorcode", None) in {sqlite3.SQLITE_NOMEM, sqlite3.SQLITE_FULL, sqlite3.SQLITE_TOOBIG}:
                raise InventoryUnavailable("inventory_resource_exhausted") from error
            raise InventoryUnavailable("inventory_sql_unverifiable") from error

    def _udf(self, callback):
        def invoke(*args):
            try:
                self.budget.check()
                return callback(*args)
            except Exception as error:
                self.error = (error if isinstance(error, InventoryUnavailable) else
                    InventoryUnavailable("inventory_resource_exhausted" if isinstance(error, MemoryError) else "inventory_payload_corrupt"))
                raise
        return invoke

    def _indexes(self):
        expected = {
            "idx_events_run": ("inbound_events", ("run_id",)),
            "idx_response_outbox_run": ("response_outbox", ("run_id", "sequence")),
            "idx_response_outbox_claim": ("response_outbox", ("adapter", "instance_id", "status", "next_attempt_at", "created_at")),
            "idx_logical_work_thread_runs_thread": ("logical_work_thread_runs", ("thread_id", "thread_generation", "bound_at", "run_id")),
            "idx_logical_work_thread_child_work_managed_run": ("logical_work_thread_child_work", ("managed_run_id", "state", "child_work_id")),
            "idx_outbound_intents_origin_run": ("outbound_intents", ("origin_run_id", "status", "created_at", "intent_id")),
            "idx_capability_d3_scope": ("capability_invocation_grants", ("run_id", "logical_work_thread_id", "catalog_generation", "status", "expires_at")),
        }
        for name, (table, columns) in expected.items():
            indices = self.connection.execute("PRAGMA index_list(" + table + ")").fetchall()
            found = next((row for row in indices if row["name"] == name), None)
            shape = tuple(row["name"] for row in self.connection.execute("PRAGMA index_info(" + name + ")"))
            if found is None or found["partial"] or shape != columns:
                raise InventoryUnavailable("inventory_schema_unverifiable")
        for table, key in (("runs", "run_id"), ("inbound_events", "event_id"), ("agent_sessions", "run_id")):
            primary = tuple(row["name"] for row in self.connection.execute("PRAGMA table_info(" + table + ")") if row["pk"])
            if primary != (key,):
                raise InventoryUnavailable("inventory_schema_unverifiable")

    def rows(self, table, *, schema="main"):
        if table not in TABLES + WB_TABLES or schema not in {"main", "legacy_wb"}:
            raise InventoryUnavailable("inventory_schema_unverifiable")
        columns = tuple(row["name"] for row in self.connection.execute("PRAGMA " + schema + ".table_info(" + table + ")")
            if row["type"].upper() in {"TEXT", "BLOB"})
        self._columns[(schema, table)] = columns
        lengths = ",".join("length(CAST(\"" + column + "\" AS BLOB))" for column in columns)
        cursor = self.execute("SELECT rowid," + lengths + " FROM " + schema + "." + table)
        try:
            while True:
                batch = cursor.fetchmany(128)
                if not batch:
                    break
                for header in batch:
                    self.budget.check()
                    if sum(value or 0 for value in tuple(header)[1:]) > self.budget.row_bytes:
                        raise InventoryUnavailable("inventory_resource_exhausted")
                    row = self.execute("SELECT rowid AS audit_rowid,* FROM " + schema + "." + table + " WHERE rowid=?", (header[0],)).fetchone()
                    self.budget.scanned += 1
                    yield row
        except sqlite3.Error as error:
            self.budget.check()
            raise InventoryUnavailable("inventory_sql_unverifiable") from error
        finally:
            cursor.close()

    def row(self, table, rowid, *, schema="main"):
        self.budget.check()
        return self.execute("SELECT rowid AS audit_rowid,* FROM " + schema + "." + table + " WHERE rowid=?", (rowid,)).fetchone()

    def _remember(self, key, value, size):
        size = max(size, _retained_size(value, MAX_CACHE_BYTES)) + sys.getsizeof(key) + sum(sys.getsizeof(item) for item in key)
        if size <= MAX_CACHE_BYTES:
            while self.cache and (len(self.cache) >= MAX_CACHE_ENTRIES or self.cache_bytes + size > MAX_CACHE_BYTES):
                _, (_, old_size) = self.cache.popitem(last=False)
                self.cache_bytes -= old_size
            self.cache[key] = value, size
            self.cache_bytes += size
            self.peak_entries = max(self.peak_entries, len(self.cache))
            self.peak_bytes = max(self.peak_bytes, self.cache_bytes)
        return value

    def _cached(self, key):
        item = self.cache.get(key)
        if item is not None:
            self.cache.move_to_end(key)
            return item[0]
        return None

    def record(self, run_id):
        key = ("run", run_id)
        cached = self._cached(key)
        if cached is not None:
            return cached
        self.record_reads += 1
        row = self.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        return self._remember(key, self.decode("runs", row), row["payload_bytes"])

    def event_run(self, event_id):
        key = ("event", event_id)
        cached = self._cached(key)
        if cached is not None:
            return cached
        self.event_reads += 1
        row = self.execute("SELECT * FROM inbound_events WHERE event_id=?", (event_id,)).fetchone()
        if row is None:
            return None
        self.decode("inbound_events", row)
        return self._remember(key, row["run_id"], len(event_id.encode()) + len(row["run_id"].encode()))

    def payload(self, row, prefix="payload"):
        return checked_payload(row, self.codec, prefix, budget=self.budget)

    def decode(self, table, row):
        try:
            return self._decode(table, row)
        except InventoryUnavailable:
            raise
        except MemoryError as error:
            raise InventoryUnavailable("inventory_resource_exhausted") from error
        except Exception as error:
            raise InventoryUnavailable("inventory_payload_corrupt") from error

    def _decode(self, table, row):
        if table == "runs":
            value = self.payload(row)
            record = SQLiteRunRepository(_ReadPort(self.connection), _DecodedCodec(row, value))._decode_record(row)
            if (str(record.state.run_id) != row["run_id"] or record.state.revision != row["revision"]
                    or row["status"] != "quarantined" and record.state.status.value != row["status"]):
                raise ValueError("Run index mismatch")
            return record
        if table == "inbound_events":
            event = InboundEvent.model_validate(self.payload(row))
            if str(event.event_id) != row["event_id"] or event.deduplication_key != row["deduplication_key"]:
                raise ValueError("Event index mismatch")
            return event
        if table == "agent_sessions":
            value = AgentSession.model_validate(self.payload(row))
            if str(value.run_id) != row["run_id"] or value.revision != row["revision"]:
                raise ValueError("Agent session index mismatch")
            return value
        if table == "response_outbox":
            value = HubResponse.model_validate(self.payload(row))
            if (str(value.run_id) != row["run_id"] or str(value.response_id) != row["response_id"] or value.sequence != row["sequence"]
                    or value.reply_target.adapter != row["adapter"] or value.reply_target.instance_id != row["instance_id"]
                    or response_content_hash(value) != row["content_hash"]
                    or row["status"] not in {"pending", "leased", "delivered", "publication_uncertain", "dead_letter"}):
                raise ValueError("Response index/lane mismatch")
            if row["prepared_delivery"] is not None:
                json.loads(row["prepared_delivery"])
            return value
        if table == "tool_executions":
            request = ToolExecutionRequest.model_validate(self.payload(row, "request"))
            if str(request.run_id) != row["run_id"] or str(request.execution_id) != row["execution_id"] or str(request.tool_call_id) != row["tool_call_id"]:
                raise ValueError("Tool index mismatch")
            result = ToolExecutionResult.model_validate(self.payload(row, "result")) if row["result_payload"] is not None else None
            if row["status"] not in {"reserved", "completed"} or row["status"] == "completed" and result is None:
                raise ValueError("Tool lane mismatch")
            ToolEffectStage(row["effect_stage"])
            if result is not None and (str(result.run_id) != row["run_id"] or str(result.execution_id) != row["execution_id"]):
                raise ValueError("Tool result index mismatch")
            optional = {}
            for prefix, model in (("caller_binding", ToolExecutionCallerBinding), ("invocation_grant", CapabilityInvocationGrant),
                    ("effect_receipt", ToolEffectReceipt), ("late_result", ToolExecutionResult),
                    ("delivery_receipt", ToolResultDeliveryReceipt)):
                if row[prefix + "_payload"] is not None:
                    optional[prefix] = model.model_validate(self.payload(row, prefix))
            if row["evidence_payload"] is not None:
                evidence = self.payload(row, "evidence")
                late = optional.get("late_result")
                if result is None or evidence != build_safe_t0(request, result,
                        binding=optional.get("caller_binding"), effect_stage=ToolEffectStage(row["effect_stage"]),
                        effect_receipt=optional.get("effect_receipt"), invocation_grant=optional.get("invocation_grant"),
                        delivery_receipt=optional.get("delivery_receipt"),
                        late_result=late.model_dump(mode="json") if late is not None else None):
                    raise ValueError("Historical evidence projection mismatch")
            return request, result
        if table == "agent_tasks":
            return SQLiteAgentTaskRepository._decode(row)
        decoders = {"logical_work_threads": "_decode_thread", "logical_work_thread_outbox": "_decode_outbox",
            "logical_work_thread_child_work": "_decode_child_work", "logical_work_thread_terminal_proofs": "_decode_terminal_proof",
            "logical_work_thread_terminal_authorizations": "_decode_terminal_authorization"}
        if table in decoders:
            return getattr(SQLiteLogicalWorkThreadRepository, decoders[table])(row)
        if table == "logical_work_thread_runs":
            if row["binding_kind"] not in {"new_run", "same_path_handoff"} or type(row["thread_generation"]) is not int or row["thread_generation"] < 1:
                raise ValueError("Thread binding lane mismatch")
            datetime.fromisoformat(row["bound_at"])
            return None
        if table == "outbound_intents":
            value = OutboundIntent.model_validate(self.payload(row))
            if value.origin_run_id != row["origin_run_id"] or value.intent_id != row["intent_id"] or value.status.value != row["status"]:
                raise ValueError("Intent index mismatch")
            return value
        if table == "capability_invocation_grants":
            if row["status"] not in {"issued", "consumed", "revoked", "expired", "exhausted"}:
                raise ValueError("Grant lane mismatch")
            return CapabilityDisclosureRepository._decode_d3(row)
        if table == "scheduled_tasks":
            value = ScheduledTask.model_validate(self.payload(row))
            if str(value.schedule_id) != row["schedule_id"] or value.status.value != row["status"] or value.last_run_id != row["last_run_id"]:
                raise ValueError("Schedule index mismatch")
            return value
        if table == "run_recovery_quarantine":
            HubRunStatus(row["original_status"])
            datetime.fromisoformat(row["quarantined_at"])
            return None
        raise ValueError("Unknown audit table")

    def _validate_root_index(self, record):
        event = record.root_event
        self.root_index_reads += 1
        row = self.execute("SELECT event_id,run_id,deduplication_key,payload_sha256,payload_bytes "
            "FROM inbound_events WHERE event_id=?", (event.event_id,)).fetchone()
        encoded = self.codec.encode(event.model_dump(mode="json"))
        self.root_canonical_encodes += 1
        self.budget.charge(encoded.uncompressed_bytes * 2)
        # The later inbound phase checks every original payload/model. Its index
        # must also designate this exact root in the same pinned snapshot.
        if (record.state.inbound_event_id != event.event_id or row is None
                or row["event_id"] != event.event_id or row["run_id"] != record.state.run_id
                or row["deduplication_key"] != event.deduplication_key
                or row["payload_sha256"] != encoded.sha256 or row["payload_bytes"] != encoded.uncompressed_bytes):
            raise InventoryUnavailable("inventory_payload_corrupt")

    def validate_history(self):
        started = time.monotonic()
        previous = self.budget.payload_checks, self.budget.zlib_preflights, self.budget.zlib_decodes
        try:
            self._validate_history()
        finally:
            self.history_milliseconds = int((time.monotonic() - started) * 1000)
            self.history_payload_checks = self.budget.payload_checks - previous[0]
            self.history_zlib_preflights = self.budget.zlib_preflights - previous[1]
            self.history_zlib_decodes = self.budget.zlib_decodes - previous[2]

    def _validate_history(self):
        for table in TABLES:
            for row in self.rows(table):
                value = self.decode(table, row)
                if table == "runs":
                    self._validate_root_index(value)
        if self.has_workbench:
            from workbench_bootstrap import bootstrap_workbench
            bootstrap_workbench()
            from core.yichen_llm_workbench.v2.standard_port_contracts import StandardTaskSubmitRequest, StandardTaskSubmitResponse
            from core.yichen_llm_workbench.v2.terminal_reports import TerminalReport
            for table in WB_TABLES:
                for row in self.rows(table, schema="legacy_wb"):
                    if table == "workbench_bindings":
                        self._wb_owner(row["binding_json"])
                        for name, model in (("request_json", StandardTaskSubmitRequest), ("submission_json", StandardTaskSubmitResponse), ("report_json", TerminalReport)):
                            if row[name] is not None:
                                self.budget.charge(len(row[name].encode("utf-8")) * 2)
                                try:
                                    model.model_validate_json(row[name])
                                except Exception as error:
                                    raise InventoryUnavailable("inventory_payload_corrupt") from error

    def is_seed(self, record):
        event = record.root_event
        marker = event.source.metadata.get("mobile_workspace", {})
        if not isinstance(marker, dict):
            raise InventoryUnavailable("inventory_source_unverifiable")
        return (str(record.state.run_id) in self.admitted_runs or marker.get("source_key") in self.source_keys
            or event.source.adapter == "yichen_framework" and event.source.instance_id == self.source_workspace_id)

    def _seed_value(self, run_id, kind, payload, sha256, size):
        self.seed_calls += 1
        row = dict(run_id=run_id, payload_codec=kind, payload=payload, payload_sha256=sha256, payload_bytes=size)
        value = self.payload(row)
        event = InboundEvent.model_validate(value["root_event"])
        marker = event.source.metadata.get("mobile_workspace", {})
        if not isinstance(marker, dict):
            raise InventoryUnavailable("inventory_source_unverifiable")
        return int(run_id in self.admitted_runs or marker.get("source_key") in self.source_keys
            or event.source.adapter == "yichen_framework" and event.source.instance_id == self.source_workspace_id)

    def _handoff_value(self, kind, payload, sha256, size):
        self.handoff_calls += 1
        value = self.payload(dict(payload_codec=kind, payload=payload, payload_sha256=sha256, payload_bytes=size))
        result = AgentSession.model_validate(value).handoff_source_run_id
        return str(result) if result is not None else None

    def _wb_owner(self, value):
        self.owner_calls += 1
        self.budget.check()
        size = len(value.encode("utf-8"))
        if size > self.budget.row_bytes:
            raise InventoryUnavailable("inventory_resource_exhausted")
        self.budget.charge(size * 2)
        parsed = json.loads(value)
        owner = parsed["request"]["owner_run_id"]
        if type(owner) is not str or not 1 <= len(owner) <= 128:
            raise InventoryUnavailable("inventory_source_unverifiable")
        return owner

    def relevant(self):
        wb = ("SELECT rowid AS wb_id,local_task_id,legacy_wb_owner(binding_json) AS owner_id FROM legacy_wb.workbench_bindings"
            if self.has_workbench else "SELECT NULL AS wb_id,NULL AS local_task_id,NULL AS owner_id WHERE 0")
        wb_edges = ("UNION ALL SELECT 'run',w.owner_id,0,'run',f.run_id,0 FROM wb_owners w JOIN legacy_wb.workbench_feedback_runs f ON f.local_task_id=w.local_task_id"
            if self.has_workbench else "")
        stages = ["SELECT 'node' AS kind,n.node_key AS key,NULL AS extra,0 AS flag FROM nodes n WHERE n.node_kind='run'"]
        if self.has_workbench:
            stages = ["SELECT 'wb_binding' AS kind,w.wb_id AS key,NULL AS extra,0 AS flag FROM wb_candidates w",
                "SELECT 'wb_abandoned',a.rowid,NULL,0 FROM legacy_wb.workbench_abandoned_bindings a WHERE a.owner_run_id IN (SELECT node_key FROM nodes WHERE node_kind='run') OR a.local_task_id IN (SELECT local_task_id FROM wb_candidates)",
                "SELECT 'wb_feedback',f.rowid,NULL,0 FROM legacy_wb.workbench_feedback_runs f WHERE f.local_task_id IN (SELECT local_task_id FROM wb_candidates)", *stages]
        for table, field, tag in (("run_recovery_quarantine", "run_id", "quarantine"), ("agent_sessions", "run_id", "agent"),
                ("tool_executions", "run_id", "tool"), ("agent_tasks", "owner_run_id", "task"),
                ("outbound_intents", "origin_run_id", "intent"), ("capability_invocation_grants", "run_id", "grant"),
                ("scheduled_tasks", "last_run_id", "scheduled")):
            stages.append("SELECT '" + tag + "',x.rowid,NULL,0 FROM " + table + " x JOIN nodes n ON n.node_kind='run' AND n.node_key=x." + field)
        stages.extend([
            "SELECT 'response',x.rowid,NULL,CASE WHEN n.node_key IS NULL THEN 0 ELSE 1 END FROM response_outbox x LEFT JOIN nodes n ON n.node_kind='run' AND n.node_key=x.run_id WHERE n.node_key IS NOT NULL OR (x.adapter='yichen_framework' AND x.instance_id=?)",
            "SELECT 'thread',x.rowid,NULL,0 FROM logical_work_threads x JOIN nodes n ON n.node_kind='thread' AND n.node_key=x.thread_id AND n.generation=x.thread_generation",
            "SELECT 'thread_outbox',x.rowid,NULL,0 FROM logical_work_thread_outbox x JOIN nodes n ON n.node_kind='thread' AND n.node_key=x.thread_id AND n.generation=x.thread_generation",
            "SELECT 'child',x.rowid,NULL,0 FROM logical_work_thread_child_work x WHERE x.owner_run_id IN (SELECT node_key FROM nodes WHERE node_kind='run') OR x.managed_run_id IN (SELECT node_key FROM nodes WHERE node_kind='run')",
        ])
        stages = ["SELECT " + str(index) + " AS audit_phase," + query[len("SELECT "):] for index, query in enumerate(stages)]
        sql = """WITH RECURSIVE
            seeds AS MATERIALIZED (SELECT run_id FROM runs WHERE legacy_seed(run_id,payload_codec,payload,payload_sha256,payload_bytes)=1),
            handoffs AS MATERIALIZED (SELECT run_id,legacy_handoff(payload_codec,payload,payload_sha256,payload_bytes) AS parent FROM agent_sessions),
            wb_owners AS MATERIALIZED (""" + wb + """),
            edges(a_kind,a_key,a_gen,b_kind,b_key,b_gen) AS MATERIALIZED (
                SELECT 'run',a.owner_run_id,0,'run',e.run_id,0 FROM agent_tasks a JOIN inbound_events e ON e.event_id=a.feedback_event_id
                UNION ALL SELECT 'run',parent,0,'run',run_id,0 FROM handoffs WHERE parent IS NOT NULL
                UNION ALL SELECT 'run',owner_run_id,0,'run',managed_run_id,0 FROM logical_work_thread_child_work WHERE managed_run_id IS NOT NULL
                UNION ALL SELECT 'run',source_run_id,0,'run',handoff_target_run_id,0 FROM logical_work_thread_terminal_authorizations WHERE handoff_target_run_id IS NOT NULL
                UNION ALL SELECT 'run',run_id,0,'thread',thread_id,thread_generation FROM logical_work_thread_runs
                UNION ALL SELECT 'thread',thread_id,thread_generation,'run',run_id,0 FROM logical_work_thread_runs
                """ + wb_edges + """),
            nodes(node_kind,node_key,generation) AS MATERIALIZED (
                SELECT 'run',run_id,0 FROM seeds
                UNION SELECT e.b_kind,e.b_key,e.b_gen FROM nodes n JOIN edges e ON e.a_kind=n.node_kind AND e.a_key=n.node_key AND e.a_gen=n.generation),
            wb_candidates AS MATERIALIZED (SELECT w.* FROM wb_owners w JOIN nodes n ON n.node_kind='run' AND n.node_key=w.owner_id)
            SELECT kind,key,extra,flag FROM (""" + " UNION ALL ".join(stages) + ") ORDER BY audit_phase"
        started = time.monotonic()
        self.closure_executions += 1
        cursor = self.execute(sql, (self.source_workspace_id,))
        self._active_cursor = cursor
        try:
            while True:
                try:
                    item = cursor.fetchone()
                except sqlite3.Error as error:
                    if self.error is not None:
                        raise self.error from error
                    self.budget.check()
                    raise InventoryUnavailable("inventory_sql_unverifiable") from error
                if item is None:
                    break
                self.budget.check()
                yield item
        finally:
            self.closure_milliseconds = int((time.monotonic() - started) * 1000)
            cursor.close()
            if self._active_cursor is cursor:
                self._active_cursor = None

    def metrics(self):
        return dict(scanned_rows=self.budget.scanned, decoded_work_bytes=self.budget.decoded,
            compressed_work_bytes=self.budget.compressed, cache_peak_entries=self.peak_entries,
            cache_peak_bytes=self.peak_bytes, active_candidates=self.budget.active, proof_retained_bytes=self.budget.retained,
            scan_elapsed_milliseconds=int((time.monotonic() - self.started) * 1000), history_milliseconds=self.history_milliseconds,
            closure_consume_milliseconds=self.closure_milliseconds, scan_attempts=1, closure_executions=self.closure_executions,
            payload_check_calls=self.budget.payload_checks, original_codec_decode_calls=self.budget.codec_decodes,
            bounded_zlib_preflight_calls=self.budget.zlib_preflights, original_zlib_decode_calls=self.budget.zlib_decodes,
            history_payload_check_calls=self.history_payload_checks, history_zlib_preflight_calls=self.history_zlib_preflights,
            history_original_zlib_decode_calls=self.history_zlib_decodes, seed_udf_calls=self.seed_calls,
            handoff_udf_calls=self.handoff_calls, workbench_owner_decode_calls=self.owner_calls,
            record_point_reads=self.record_reads, event_point_reads=self.event_reads,
            root_index_reads=self.root_index_reads, root_canonical_encode_calls=self.root_canonical_encodes)
