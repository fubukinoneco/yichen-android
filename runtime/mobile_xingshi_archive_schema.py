"""Trusted-schema archive checks, not backup authority or a restore executor.

Only original local DDL creates private validation databases. Package cells are
bound parameters, never SQL. Password, quiescence, foreign signatures and restore
publication remain separate owner responsibilities, not claims of this module.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import tempfile
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import mobile_xingshi_archive as framing
from mobile_xingshi_origin_baselines import (
    OriginBaselineError, archive_origin_baselines, verified_m01_heads,
)
from core.beichen_hub.xingshi_graph import notebook_v3 as notebook
from xingshi_business import XingshiBusinessStore
from xingshi_business_contracts import DATASETS
from xingshi_business_memory import MaintainedXingshiMemoryStore
from xingshi_contracts import XingshiInvalidRequest, checked_hash, checked_int, checked_text
from xingshi_jobs import XingshiJobQueue
from xingshi_sqlite import XingshiSqliteDatabase, _DDL as MEMORY_DDL
from mobile_memory_segments import (
    SEGMENT_COMPONENT, SEGMENT_DDL, SEGMENT_TABLES, SEGMENT_VERSION,
    segment_origin_range, validate_segment_storage,
)


class ArchiveSchemaError(ValueError):
    def __init__(self, code: str, *, domain: str | None = None, table: str | None = None):
        self.code = "mobile.xingshi_archive_schema." + code
        self.domain, self.table = domain, table
        # Do not expose SQLite errors, paths, cells or historical bodies.
        super().__init__(self.code)


def _reject(code, domain=None, table=None):
    raise ArchiveSchemaError(code, domain=domain, table=table)


@dataclass(frozen=True)
class ArchiveSchemaEvidence:
    formal_person_id: str
    source_workspace_id: str
    components: tuple[tuple[str, int], ...]
    absent_groups: tuple[str, ...]
    table_rows: tuple[tuple[str, str, int], ...]
    input_kind: str
    archive_sha256: str | None
    verified_layers: tuple[str, ...]
    not_verified: tuple[str, ...]


@dataclass(frozen=True)
class _Profile:
    columns: tuple[tuple[str, str, int, Any, int], ...]
    foreign_keys: tuple[tuple[Any, ...], ...]
    unique_keys: tuple[tuple[tuple[Any, ...], ...], ...]
    check_constraints: tuple[tuple[str, ...], ...]

    @property
    def names(self):
        return tuple(column[0] for column in self.columns)


@dataclass(frozen=True)
class _HistoricalNamespace:
    # Data-only reference for the original ancestry reader. Deliberately NOT
    # an AuthenticatedXingshiScope: no auth/session/generation or access grant.
    workspace_id: str


_SQL_TOKEN = re.compile(
    r"\s+|--[^\r\n]*|/\*[\s\S]*?\*/|'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\""
    r"|`(?:[^`]|``)*`|\[[^\]]*\]|[A-Za-z_][A-Za-z_0-9]*"
    r"|[0-9]+(?:\.[0-9]+)?|!=|<>|<=|>=|\|\||[(),.*+/%=<>~-]"
)


def _checks(sql):
    # SQLite exposes columns/keys through structured PRAGMAs but not CHECKs.
    # This is a conservative lexical fingerprint, NOT a SQL executor/parser:
    # keep literal bytes, ignore outside whitespace/comments, match the trusted
    # original expressions exactly. Unknown syntax is rejected, not guessed.
    tokens, offset = [], 0
    for match in _SQL_TOKEN.finditer(sql):
        if match.start() != offset:
            _reject("schema_sql_unrecognized")
        offset = match.end()
        raw = match.group()
        if not raw.isspace() and not raw.startswith(("--", "/*")):
            tokens.append(raw if raw.startswith(("'", '"', "`", "[")) else raw.lower())
    if offset != len(sql):
        _reject("schema_sql_unrecognized")
    checks, index = [], 0
    while index < len(tokens):
        if tokens[index] != "check":
            index += 1
            continue
        start = index + 1
        if start == len(tokens) or tokens[start] != "(":
            _reject("schema_sql_unrecognized")
        depth, index = 1, start + 1
        while index < len(tokens) and depth:
            if tokens[index] == "(":
                depth += 1
            elif tokens[index] == ")":
                depth -= 1
            index += 1
        if depth:
            _reject("schema_sql_unrecognized")
        checks.append(tuple(tokens[start:index]))
    return tuple(sorted(checks))


def _profile(connection, table):
    kind = connection.execute("SELECT type,sql FROM sqlite_master WHERE name=?", (table,)).fetchone()
    if kind is None:
        return None
    if kind[0] != "table":
        _reject("not_a_table", table=table)
    rows = connection.execute(
        'SELECT name,type,"notnull",dflt_value,pk,hidden FROM pragma_table_xinfo(?)', (table,)
    ).fetchall()
    if any(row[5] != 0 for row in rows):
        _reject("hidden_column", table=table)
    columns = tuple((row[0], row[1].upper(), row[2], row[3], row[4]) for row in rows)
    groups = {}
    for row in connection.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,)):
        groups.setdefault(row[0], []).append((row[1], tuple(row[2:])))
    foreign_keys = tuple(sorted(tuple(item[1] for item in sorted(group))
                                for group in groups.values()))
    keys = []
    for index in connection.execute("SELECT * FROM pragma_index_list(?)", (table,)):
        if index[2]:
            if index[4]:
                _reject("partial_unique_index", table=table)
            keys.append(tuple((row[2], row[3], row[4]) for row in connection.execute(
                "SELECT * FROM pragma_index_xinfo(?) ORDER BY seqno", (index[1],)) if row[5]))
    return _Profile(columns, foreign_keys, tuple(sorted(keys)), _checks(kind[1]))


def _check_profile(actual, expected, domain, table):
    if set(actual.names) != set(expected.names):
        _reject("column_inventory", domain, table)
    wanted = {column[0]: column for column in expected.columns}
    for column in actual.columns:
        baseline = wanted[column[0]]
        # Original 2 -> 3 migration adds these defaults. ALTER also changes
        # physical column order; every row is therefore mapped by column name.
        migrated = (domain == "notebook" and table == "thread_ledger_tombstones"
                    and column[0] in {"terminal_proof_id", "terminal_proof_receipt_id"}
                    and column[3] == "'legacy-unverified'"
                    and (*column[:3], None, column[4]) == baseline)
        if column != baseline and not migrated:
            _reject("column_definition", domain, table)
    if actual.foreign_keys != expected.foreign_keys or actual.unique_keys != expected.unique_keys:
        _reject("key_definition", domain, table)
    if actual.check_constraints != expected.check_constraints:
        _reject("check_definition", domain, table)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _reject("duplicate_json_key")
        result[key] = value
    return result


def _parse(raw):
    try:
        return json.loads(raw, object_pairs_hook=_pairs,
                          parse_constant=lambda _: _reject("invalid_json"))
    except ArchiveSchemaError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise ArchiveSchemaError("invalid_json") from None


def _object(raw):
    value = _parse(raw)
    if type(value) is not dict:
        _reject("json_object_required")
    return value


def _same(value, row, fields, table):
    if any(key not in value or type(value[key]) is not type(row[key])
           or value[key] != row[key] for key in fields):
        _reject("json_index_binding", "formal", table)


class _ValidationMemoryStore(MaintainedXingshiMemoryStore):
    def __init__(self, database, *, canonical_port):
        self.origin_baselines = {}
        super().__init__(database, canonical_port=canonical_port)

    def _verified_heads(self, connection, workspace):
        baseline = self.origin_baselines.get(workspace, 0)
        if baseline == 0:
            return super()._verified_heads(connection, workspace)
        return verified_m01_heads(
            connection, workspace, origin_baseline=baseline, canonical_port=self._canonical,
        )


@contextmanager
def _validation_databases(scratch_directory, canonical_port):
    root = Path(scratch_directory)
    if root.is_symlink() or not root.is_dir():
        _reject("scratch_directory_invalid")
    with tempfile.TemporaryDirectory(prefix="xingshi-schema-", dir=root) as temporary:
        formal, notes = None, None
        try:
            formal = XingshiSqliteDatabase(Path(temporary) / "formal.sqlite3")
            memory = _ValidationMemoryStore(formal, canonical_port=canonical_port)
            business = XingshiBusinessStore(formal, memory, access_port=None,
                                           canonical_port=canonical_port)
            formal.initialize_schema(SEGMENT_COMPONENT, SEGMENT_VERSION, SEGMENT_DDL)
            notes = sqlite3.connect(str(Path(temporary) / "notebook.sqlite3"), isolation_level=None)
            notes.row_factory = sqlite3.Row
            notes.execute("PRAGMA cache_size=-4096")
            notes.executescript(notebook.NOTEBOOK_V3_SCHEMA)
            connections = {"formal": formal._connection, "notebook": notes}
            # Check forward references only after every table has loaded.
            for connection in connections.values():
                connection.execute("PRAGMA foreign_keys=OFF")
                connection.execute("BEGIN")
            yield connections, memory, business
        finally:
            if notes is not None:
                notes.close()
            if formal is not None:
                formal.close()


def _profiles(connections):
    return {(domain, table): _profile(connections[domain], table)
            for domain, tables in framing.TABLES.items() for table in tables}


def _groups():
    with sqlite3.connect(":memory:") as reference:
        for statement in MEMORY_DDL:
            reference.execute(statement)
        memory = {table for table in framing.TABLES["formal"]
                  if _profile(reference, table) is not None}
    other = set(framing.TABLES["formal"]) - memory - {
        "xingshi_job_queue", "xingshi_memory_maintenance_proofs", "backup_change_ledger",
        framing.RECEIPT_TABLE, *SEGMENT_TABLES}
    return {
        "formal_memory": ("formal", memory),
        "xingshi.jobs": ("formal", {"xingshi_job_queue"}),
        "xingshi.formal.business": ("formal", other),
        SEGMENT_COMPONENT: ("formal", set(SEGMENT_TABLES)),
        "notebook": ("notebook", set(framing.TABLES["notebook"])),
    }


def _check_groups(present, versions):
    absent = []
    for group, (domain, names) in _groups().items():
        available = names & {table for item_domain, table in present if item_domain == domain}
        if available and available != names:
            _reject("partial_schema_group", domain)
        exists = bool(available)
        if group == "formal_memory" and not exists:
            _reject("formal_memory_missing")
        if not exists:
            absent.append(group)
        if group != "notebook" and exists != (group in versions):
            _reject("component_presence", domain)
    if "xingshi.formal.business" in versions and "xingshi.jobs" not in versions:
        _reject("business_requires_jobs")
    if ("formal", "backup_change_ledger") in present and "xingshi.formal.business" not in versions:
        _reject("mutation_history_requires_business")
    receipts = ("formal", framing.RECEIPT_TABLE) in present
    if (receipts != (framing.RECEIPT_COMPONENT in versions)
            or receipts and "xingshi.formal.business" not in versions):
        _reject("business_receipt_component_presence")
    maintenance = ("formal", "xingshi_memory_maintenance_proofs") in present
    if maintenance != ("xingshi.formal.maintenance" in versions or "xingshi.formal.business" in versions):
        _reject("maintenance_presence")
    if "xingshi.formal.maintenance" not in versions:
        absent.append("xingshi.formal.maintenance")
    return tuple(sorted(absent))


def _versions(connection):
    row = connection.execute("SELECT type FROM sqlite_master WHERE name='xingshi_schema_versions'").fetchone()
    if row is None or row[0] != "table":
        _reject("component_metadata_missing")
    with sqlite3.connect(":memory:") as reference:
        reference.execute("CREATE TABLE xingshi_schema_versions (component TEXT PRIMARY KEY, version INTEGER NOT NULL CHECK(version > 0))")
        _check_profile(_profile(connection, "xingshi_schema_versions"),
                       _profile(reference, "xingshi_schema_versions"), "formal", "xingshi_schema_versions")
    values = {name: version for name, version in connection.execute(
        "SELECT component,version FROM xingshi_schema_versions") if name in framing.COMPONENT_VERSIONS}
    _check_versions(values)
    return values


def _check_versions(values):
    if (type(values) is not dict or set(values) - set(framing.COMPONENT_VERSIONS)
            or any(type(version) is not int or version != framing.COMPONENT_VERSIONS[name]
                   for name, version in values.items())):
        _reject("component_version")


def _load(connection, profile, columns, rows, domain, table, totals):
    if len(columns) != len(set(columns)) or set(columns) != set(profile.names):
        _reject("column_inventory", domain, table)
    definitions = {item[0]: item for item in profile.columns}
    count = 0
    # These identifiers must match our fixed schema; package SQL is never read.
    sql = (f'INSERT INTO "{table}" (' + ",".join(f'"{name}"' for name in columns)
           + ") VALUES (" + ",".join("?" for _ in columns) + ")")
    for cells in rows:
        if len(cells) != len(columns):
            _reject("row_width", domain, table)
        for name, value in zip(columns, cells):
            _, kind, not_null, _, primary = definitions[name]
            if value is None:
                if not_null or primary:
                    _reject("null_required_cell", domain, table)
            elif (kind == "INTEGER" and (type(value) is not int or not -(1 << 63) <= value < (1 << 63))
                  or kind == "TEXT" and type(value) is not str or kind not in {"INTEGER", "TEXT"}):
                _reject("cell_type", domain, table)
            if value is not None and name.endswith("_json"):
                _parse(value)
            if value is not None and name.endswith("_sha256"):
                checked_hash(value)
        encoded = json.dumps(list(cells), ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8") + b"\n"
        totals[0] += len(encoded)
        if len(encoded) > framing.ROW_LIMIT or totals[0] > framing.TOTAL_LIMIT:
            _reject("row_or_archive_limit", domain, table)
        try:
            connection.execute(sql, tuple(cells))
        except sqlite3.IntegrityError:
            _reject("row_constraint", domain, table)
        count += 1
    return count


def _exists(connection, table, fields):
    sql = f'SELECT 1 FROM "{table}" WHERE ' + " AND ".join(f'"{key}"=?' for key in fields)
    return connection.execute(sql, tuple(fields.values())).fetchone() is not None


def _require(connection, table, fields):
    if not _exists(connection, table, fields):
        _reject("dependency_missing", table=table)


def _memory_closure(connection, memory, formal_person_id, workspace):
    if (not _exists(connection, "formal_memory_source_bindings", {
            "workspace_id": workspace, "person_id": formal_person_id})
            or connection.execute("SELECT 1 FROM formal_memory_source_bindings WHERE person_id<>? LIMIT 1",
                                  (formal_person_id,)).fetchone()):
        _reject("source_identity_binding")
    for row in connection.execute("SELECT * FROM formal_memory_source_bindings"):
        for key in ("workspace_id", "person_id", "source_scope_id"):
            checked_text(row[key])
        for table in ("formal_settings", "formal_memory_m01_watermarks", "formal_memory_organizer_commit_heads"):
            _require(connection, table, {"workspace_id": row["workspace_id"]})
        heads = memory._verified_heads(connection, row["workspace_id"])
        for table, key, head in zip(("formal_memory_m01_origins", "formal_memory_organizer_inputs"),
                                    ("origin_m01_seq", "organizer_input_seq"), heads):
            if table == "formal_memory_m01_origins":
                first, last, count = segment_origin_range(connection, row["workspace_id"])
                if count and last != head:
                    _reject("noncontiguous_source_head", "formal", table)
            else:
                count, first = connection.execute(
                    f'SELECT count(*),min("{key}") FROM "{table}" WHERE workspace_id=?',
                    (row["workspace_id"],)).fetchone()
            baseline = memory.origin_baselines.get(row["workspace_id"], 0) if table == "formal_memory_m01_origins" else 0
            if count != head - baseline or count and first != baseline + 1:
                _reject("noncontiguous_source_head", "formal", table)
    for table in framing.TABLES["formal"]:
        if "workspace_id" in _profile(connection, table).names:
            if connection.execute(f'SELECT 1 FROM "{table}" WHERE workspace_id NOT IN '
                                  '(SELECT workspace_id FROM formal_memory_source_bindings) LIMIT 1').fetchone():
                _reject("workspace_dependency", "formal", table)
    for row in connection.execute("SELECT workspace_id,canonical_memory_id FROM formal_memory_identity_registry"):
        _require(connection, "formal_memory_records", dict(row))
    validate_segment_storage(connection, memory._canonical)
    for row in connection.execute("SELECT workspace_id,canonical_memory_id FROM formal_memory_records"):
        memory._read_verified(connection, row[0], row[1])
    for row in connection.execute("SELECT * FROM formal_memory_local_date_ordinals"):
        highest = connection.execute("SELECT max(local_date_ordinal) FROM formal_memory_identity_registry WHERE workspace_id=? AND workspace_local_date=?",
                                     (row["workspace_id"], row["workspace_local_date"])).fetchone()[0] or 0
        if row["last_allocated_ordinal"] < highest:
            _reject("identity_ordinal_head")
    for row in connection.execute("SELECT * FROM formal_memory_identity_registry"):
        _require(connection, "formal_memory_local_date_ordinals", {
            "workspace_id": row["workspace_id"], "workspace_local_date": row["workspace_local_date"]})
    for row in connection.execute("SELECT * FROM formal_memory_identity_aliases"):
        if not row["alias_id"].startswith("m01:"):
            _reject("alias_source_binding")
        try:
            sequence = int(row["alias_id"][4:])
        except ValueError:
            _reject("alias_source_binding")
        if row["alias_id"] != "m01:" + str(sequence):
            _reject("alias_source_binding")
        _require(connection, "formal_memory_m01_origins", {
            "workspace_id": row["workspace_id"], "origin_m01_seq": sequence,
            "memory_id": row["canonical_memory_id"]})
    for row in connection.execute("SELECT * FROM xingshi_memory_maintenance_proofs"):
        _require(connection, "formal_memory_revisions", {
            "workspace_id": row["workspace_id"], "canonical_memory_id": row["canonical_memory_id"],
            "revision": row["revision"]})


def _run_row(connection, run_id):
    row = connection.execute("SELECT * FROM formal_runs WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        _reject("run_dependency_missing")
    return row


def _business_closure(connection, business):
    from mobile_business_mutation_receipts import project_business_receipt
    for row in connection.execute("SELECT * FROM business_mutation_receipts"):
        project_business_receipt(row)
    for row in connection.execute("SELECT * FROM xingshi_job_queue"):
        XingshiJobQueue._parse(row)
    indexed = {
        "formal_runs": ("run_id", "workspace_id", "job_id", "task_kind", "period_key", "generation", "status", "revision"),
        "formal_steps": ("run_id", "step_id", "step_kind", "status", "attempt"),
        "formal_barriers": ("run_id", "barrier_id", "barrier_kind", "status"),
        "commit_receipts": ("commit_id", "run_id", "step_id"),
        "run_receipts": ("receipt_id", "run_id", "status"),
        "formal_run_source_activations": ("run_id", "workspace_id", "task_kind", "period_key", "status"),
        "social_organization_memberships": ("workspace_id", "organization_id", "person_record_id"),
    }
    indexed.update({table: ("workspace_id", key, "revision") for table, key in DATASETS.values()})
    for table, fields in indexed.items():
        for row in connection.execute(f'SELECT * FROM "{table}"'):
            value = _object(row["record_json"])
            _same(value, row, fields, table)
            if value.get("origin_run_id") is not None:
                if ((table in {item[0] for item in DATASETS.values()} or table == "social_organization_memberships")
                        and isinstance(value.get("origin_step_id"), str)
                        and re.fullmatch(r"business_[0-9a-f]{32}", value["origin_step_id"])):
                    _direct_business_origin(connection, table, value)
                else:
                    _require(connection, "formal_runs", {"run_id": value["origin_run_id"], "workspace_id": value["workspace_id"]})
    for row in connection.execute("SELECT * FROM formal_runs"):
        job = connection.execute("SELECT * FROM xingshi_job_queue WHERE job_id=?", (row["job_id"],)).fetchone()
        if job is None or job["workspace_id"] != row["workspace_id"]:
            _reject("run_job_dependency")
        if XingshiJobQueue._parse(job)["job_type"] != "xingshi.formal." + row["task_kind"]:
            _reject("run_job_binding")
        previous = _object(row["record_json"]).get("supersedes_run_id")
        if previous is not None:
            old = _run_row(connection, previous)
            if any(old[key] != row[key] for key in ("workspace_id", "task_kind", "period_key")) or old["generation"] >= row["generation"]:
                _reject("run_ancestry_dependency")
    for row in connection.execute("SELECT * FROM formal_period_heads"):
        _require(connection, "formal_runs", {"run_id": row["head_run_id"], "workspace_id": row["workspace_id"],
            "task_kind": row["task_kind"], "period_key": row["period_key"], "generation": row["head_generation"]})
    for row in connection.execute("SELECT * FROM commit_receipts"):
        _require(connection, "formal_steps", {"run_id": row["run_id"], "step_id": row["step_id"]})
        value = _object(row["record_json"])
        if business._hash([value[key] for key in ("commit_id", "run_id", "step_id", "output_sha256", "row_counts")]) != value["commit_sha256"]:
            _reject("commit_receipt_hash")
    for table in ("formal_source_bindings", "formal_run_input_manifests", "formal_run_source_activations",
                  "formal_staged_commit_payloads", "xingshi_formal_executions", "xingshi_formal_candidates"):
        for row in connection.execute(f'SELECT * FROM "{table}"'):
            run_id = row["formal_run_id"] if table.startswith("xingshi_formal_") else row["run_id"]
            if _run_row(connection, run_id)["workspace_id"] != row["workspace_id"]:
                _reject("run_workspace_binding", "formal", table)
    if connection.execute("""SELECT 1 FROM formal_run_input_manifest_members member
            WHERE NOT EXISTS (SELECT 1 FROM formal_run_input_manifests manifest
                WHERE manifest.run_id=member.run_id) LIMIT 1""").fetchone():
        _reject("member_manifest_dependency")
    for row in connection.execute("SELECT * FROM formal_run_input_manifests"):
        value = _object(row["bundle_json"])
        _same(value, row, ("run_id", "workspace_id", "task_kind", "period_key", "bundle_sha256"), "formal_run_input_manifests")
        # The existing revision-aware parser rechecks actual ancestry in our
        # private DB. Initial-only DTO validation would reject legal maintained
        # inputs. This namespace has no native/current authorization meaning.
        business._verify_bundle(value, connection=connection,
                                scope=_HistoricalNamespace(row["workspace_id"]))
        memory_bundle = value if value["schema_version"] == 3 else value["formal_memory_source_bundle"]
        # Keep only this run's already-verified bundle, not one parse per member.
        members = {}
        for member in memory_bundle["organizer_input_manifest"]["members"]:
            sequence = member["organizer_input_seq"]
            if sequence in members:
                _reject("member_manifest_binding")
            members[sequence] = member
            if value["schema_version"] == 3:
                _require(connection, "formal_run_input_manifest_members", {
                    "run_id": row["run_id"], "organizer_input_seq": sequence})
        for stored in connection.execute("SELECT * FROM formal_run_input_manifest_members WHERE run_id=?",
                                         (row["run_id"],)):
            member = _object(stored["member_json"])
            _same(member, stored, ("organizer_input_seq", "canonical_memory_id", "memory_revision", "origin_kind"), "formal_run_input_manifest_members")
            _require(connection, "formal_memory_organizer_inputs", {
                "workspace_id": row["workspace_id"], "organizer_input_seq": stored["organizer_input_seq"],
                "canonical_memory_id": stored["canonical_memory_id"], "memory_revision": stored["memory_revision"],
                "origin_kind": stored["origin_kind"]})
            if member != members.get(stored["organizer_input_seq"]):
                _reject("member_manifest_binding")
    for row in connection.execute("SELECT * FROM formal_run_input_consumptions"):
        _require(connection, "formal_runs", {"run_id": row["run_id"], "workspace_id": row["workspace_id"], "task_kind": row["period_kind"]})
        _require(connection, "formal_run_input_manifest_members", {"run_id": row["run_id"], "organizer_input_seq": row["organizer_input_seq"]})
    for row in connection.execute("SELECT * FROM formal_source_bindings"):
        value = _object(row["receipt_json"])
        receipt = value["receipt"]
        bundle_row = connection.execute("SELECT bundle_json FROM formal_run_input_manifests WHERE run_id=?", (row["run_id"],)).fetchone()
        if (bundle_row is None or receipt["bundle"] != _object(bundle_row[0])
                or value["source_kind"] != row["source_kind"]):
            _reject("source_bundle_binding")
        view = receipt["manifest"]["reading_view"] if "manifest" in receipt else receipt["reading_view"]
        run = _object(_run_row(connection, row["run_id"])["record_json"])
        if (view["projection_ref"] != row["binding_id"] or view["projection_ref"] != row["source_ref"]
                or view["projection_sha256"] != row["source_sha256"]
                or run["source_manifest_sha256"] != row["source_sha256"]):
            _reject("source_projection_binding")
    for row in connection.execute("SELECT * FROM xingshi_formal_executions"):
        value = _object(row["binding_json"])
        _same(value, row, ("workspace_id", "formal_run_id", "step_id", "attempt", "beichen_run_id", "job_id"), "xingshi_formal_executions")
        binding = connection.execute("SELECT person_id,source_scope_id FROM formal_memory_source_bindings WHERE workspace_id=?",
                                     (row["workspace_id"],)).fetchone()
        if value.get("person_id") != binding["person_id"] or value.get("source_scope_id") != binding["source_scope_id"]:
            _reject("execution_source_binding")
        _require(connection, "formal_steps", {"run_id": row["formal_run_id"], "step_id": row["step_id"]})
    for row in connection.execute("SELECT * FROM xingshi_formal_candidates"):
        _require(connection, "formal_steps", {"run_id": row["formal_run_id"], "step_id": row["formal_step_id"]})
    for row in connection.execute("SELECT * FROM social_organization_memberships"):
        _require(connection, "social_organizations", {"workspace_id": row["workspace_id"], "organization_id": row["organization_id"]})
        _require(connection, "relationship_records", {"workspace_id": row["workspace_id"], "record_id": row["person_record_id"]})


def _direct_business_origin(connection, table, value):
    """Direct cognition rows have mutation-ledger lineage, not a fictitious formal Run."""
    keys = (("organization_id", "person_record_id") if table == "social_organization_memberships"
        else (next(key for candidate, key in DATASETS.values() if candidate == table),))
    row_key = ":".join(value[key] for key in keys)
    rows = connection.execute("SELECT row_json FROM backup_change_ledger WHERE workspace_id=? AND table_name=? AND row_key=?",
        (value["workspace_id"], table, row_key))
    origin_confirmed = current_confirmed = False
    for row in rows:
        snapshot = _object(row[0])
        if (snapshot.get("workspace_id") != value["workspace_id"]
                or any(snapshot.get(key) != value[key] for key in keys)):
            _reject("direct_mutation_ledger_binding")
        if (snapshot.get("origin_run_id") == value["origin_run_id"]
                and snapshot.get("origin_step_id") == value["origin_step_id"]
                and snapshot.get("mutation_id") == value["origin_step_id"]
                and snapshot.get("mutation_origin_run_id", snapshot.get("origin_run_id")) == value["origin_run_id"]):
            origin_confirmed = True
        if snapshot == value:
            current_confirmed = True
    if not origin_confirmed or not current_confirmed:
        _reject("direct_mutation_ledger_missing")
    for ref in value.get("source_refs", []):
        _require(connection, "formal_memory_identity_registry", {
            "workspace_id": value["workspace_id"], "canonical_memory_id": ref})


def _notebook_closure(connection, absent):
    if "notebook" in absent:
        return
    version = connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    if version is None or version[0] != str(notebook.NOTEBOOK_V3_SCHEMA_VERSION):
        _reject("notebook_version", "notebook", "schema_meta")
    if connection.execute("SELECT 1 FROM schema_meta WHERE key<>'schema_version' LIMIT 1").fetchone():
        _reject("notebook_metadata_inventory")
    fields = {row[0] for row in connection.execute("SELECT field_key FROM active_note_fields")}
    if fields != notebook.ACTIVE_NOTE_FIELD_KEYS:
        _reject("notebook_field_inventory")
    for row in connection.execute("SELECT * FROM active_note_fields"):
        notebook._decode_active_note(row)
    for row in connection.execute("SELECT * FROM thread_ledger_tasks"):
        notebook._decode_task(row)
    if connection.execute("SELECT 1 FROM thread_ledger_containers c JOIN thread_ledger_tombstones t USING(logical_work_thread_id,thread_work_generation) LIMIT 1").fetchone():
        _reject("notebook_destroyed_container")
    for row in connection.execute("SELECT * FROM active_note_field_revisions"):
        scope = [] if row["expression_scope_json"] is None else list(notebook._decode_text_list(row["expression_scope_json"]))
        payload = {key: row[key] for key in ("field_key", "revision", "content", "reason", "modified_at", "modified_by")}
        payload["expression_scope"] = scope
        if notebook._sha256_json(payload) != row["content_sha256"]:
            _reject("notebook_revision_hash")
    sequence = 0
    for row in connection.execute("SELECT * FROM notebook_backup_change_log ORDER BY change_seq"):
        sequence += 1
        if row["schema_version"] < 3:
            # Current immutable source supplies no v2 transition decoder. A
            # migrated physical schema does not prove its older log payloads.
            _reject("legacy_notebook_change_transition_unverified")
        notebook._validate_notebook_backup_change(dict(row), sequence)
    for row in connection.execute("SELECT * FROM notebook_backup_cursors"):
        if row["last_backed_up_change_seq"] > sequence:
            _reject("notebook_cursor_head")
    for row in connection.execute("SELECT * FROM active_note_reflection_reviews"):
        execution = connection.execute("SELECT field_key,target_revision,review_id FROM active_note_reflection_executions WHERE execution_id=?", (row["execution_id"],)).fetchone()
        if execution is None or tuple(execution) != (row["field_key"], row["target_revision"], row["review_id"]):
            _reject("notebook_review_binding")


def _finish(connections, memory, business, *, formal_person_id, workspace, versions,
            absent, counts, input_kind, archive_sha256, origin_baselines=None, archive_binding=None):
    if origin_baselines is not None and archive_binding is not None:
        _reject("m01_baseline_authority_ambiguous")
    sources = dict(connections["formal"].execute(
        "SELECT workspace_id,source_scope_id FROM formal_memory_source_bindings"))
    if archive_binding is not None:
        if type(archive_binding) is not dict or archive_binding.get("source_workspace_id") != workspace:
            _reject("m01_baseline_signature_mapping_invalid")
        try:
            origin_baselines = archive_origin_baselines(archive_binding, sources)
        except OriginBaselineError:
            _reject("m01_baseline_signature_mapping_invalid")
    if origin_baselines is not None:
        if not isinstance(origin_baselines, Mapping) or set(origin_baselines) != set(sources):
            _reject("m01_baseline_source_mapping_invalid")
        try:
            memory.origin_baselines = {key: checked_int(value) for key, value in origin_baselines.items()}
        except XingshiInvalidRequest:
            _reject("m01_baseline_source_mapping_invalid")
    for domain, connection in connections.items():
        if connection.execute("PRAGMA foreign_key_check").fetchone():
            _reject("foreign_key_dependency", domain)
    _memory_closure(connections["formal"], memory, formal_person_id, workspace)
    _business_closure(connections["formal"], business)
    _notebook_closure(connections["notebook"], absent)
    return ArchiveSchemaEvidence(
        formal_person_id, workspace, tuple(sorted(versions.items())), absent, tuple(counts),
        input_kind, archive_sha256,
        ("column_inventory", "trusted_types_pk_unique_check_constraints", "foreign_keys",
         "workspace_and_durable_index_dependencies", "original_current_memory_ancestry")
        + (("original_frozen_bundle_hashes",) if "xingshi.formal.business" not in absent else ())
        + (("notebook_fields_and_change_hashes",) if "notebook" not in absent else ())
        + (("source_schema_metadata",) if input_kind == "snapshots" else ()),
        ("password_authorization", "owner_quiescence", "foreign_native_signature_authenticity",
         "audit_only_m01_payload", "historical_projection_artifact_and_p0_coverage",
         "notebook_reflection_workflow_authority", "business_semantic_quality",
         "cross_device_namespace_epoch_and_crash_atomic_restore"),
    )


def _translate_errors(operation):
    try:
        return operation()
    except ArchiveSchemaError:
        raise
    except framing.CognitionArchiveError:
        raise ArchiveSchemaError("framing_invalid") from None
    except Exception:
        # Domain/storage diagnostics can contain private text. Fail closed
        # without propagating it into an external bridge error DTO.
        raise ArchiveSchemaError("original_contract_or_storage_invalid") from None


def validate_snapshots(snapshots: Mapping[str, sqlite3.Connection], *, formal_person_id: str,
                       source_workspace_id: str, scratch_directory: Path, canonical_port=None,
                       origin_baselines=None, archive_binding=None):
    """Read borrowed stable transactions; write only private validation DBs.

    The caller must hold its lifecycle lease. An active SQLite transaction alone
    neither authenticates a caller nor proves owner quiescence. Other physical
    source tables (including governance) are not row-read or exported.
    """
    def validate():
        checked_text(formal_person_id)
        checked_text(source_workspace_id)
        if (set(snapshots) != set(framing.TABLES)
                or any(not isinstance(value, sqlite3.Connection) or not value.in_transaction
                       for value in snapshots.values())):
            _reject("snapshot_transaction_required")
        with _validation_databases(scratch_directory, canonical_port) as (connections, memory, business):
            profiles = _profiles(connections)
            present, counts, totals = set(), [], [0]
            versions = _versions(snapshots["formal"])
            for (domain, table), expected in profiles.items():
                actual = _profile(snapshots[domain], table)
                count = 0
                if actual is not None:
                    _check_profile(actual, expected, domain, table)
                    present.add((domain, table))
                    count = _load(connections[domain], expected, actual.names,
                        snapshots[domain].execute(f'SELECT * FROM "{table}"'), domain, table, totals)
                counts.append((domain, table, count))
            absent = _check_groups(present, versions)
            return _finish(connections, memory, business, formal_person_id=formal_person_id,
                workspace=source_workspace_id, versions=versions, absent=absent, counts=counts,
                input_kind="snapshots", archive_sha256=None,
                origin_baselines=origin_baselines, archive_binding=archive_binding)
    return _translate_errors(validate)


def validate_archive_schema(source: Path, *, formal_person_id: str,
                            scratch_directory: Path, canonical_port=None,
                            origin_baselines=None, archive_binding=None):
    """Validate an owner-frozen private ZIP; never run package SQL or restore.

    The v1 format carries columns, not source DDL/PK declarations. Original
    column types, keys and row constraints are enforced by OUR trusted DDL.
    Digests bind loaded rows to the framing pass; they are not signatures or
    replacements for an exclusive lifecycle/private-file lease.
    """
    def validate():
        checked_text(formal_person_id)
        source_path = Path(source)
        if source_path.is_symlink() or not source_path.is_file() or source_path.stat().st_size > framing.ARCHIVE_LIMIT:
            _reject("archive_invalid")
        def digest():
            result = hashlib.sha256()
            with source_path.open("rb") as stream:
                while chunk := stream.read(65536):
                    result.update(chunk)
            return result.hexdigest()
        before = digest()
        manifest = framing.validate_archive(source_path, formal_person_id=formal_person_id)
        with _validation_databases(scratch_directory, canonical_port) as (connections, memory, business):
            profiles = _profiles(connections)
            present, counts, totals = set(), [], [0]
            with zipfile.ZipFile(source_path) as archive:
                for part in manifest["tables"]:
                    domain, table = part["domain"], part["table"]
                    count = 0
                    if part["columns"]:
                        present.add((domain, table))
                        row_hash, row_size = hashlib.sha256(), [0]
                        with archive.open(domain + "/" + table + ".jsonl") as stream:
                            def rows():
                                while raw := stream.readline(framing.ROW_LIMIT + 1):
                                    if len(raw) > framing.ROW_LIMIT or not raw.endswith(b"\n"):
                                        _reject("row_or_archive_limit", domain, table)
                                    row_hash.update(raw)
                                    row_size[0] += len(raw)
                                    values = _parse(raw)
                                    if type(values) is not list:
                                        _reject("row_width", domain, table)
                                    yield [framing.decode_cell(value) for value in values]
                            count = _load(connections[domain], profiles[(domain, table)],
                                          part["columns"], rows(), domain, table, totals)
                        if (count != part["rows"] or row_size[0] != part["bytes"]
                                or row_hash.hexdigest() != part["sha256"]):
                            _reject("archive_changed")
                    counts.append((domain, table, count))
            if digest() != before:
                _reject("archive_changed")
            absent = _check_groups(present, manifest["components"])
            return _finish(connections, memory, business, formal_person_id=formal_person_id,
                workspace=manifest["source_workspace_id"], versions=manifest["components"],
                absent=absent, counts=counts, input_kind="archive", archive_sha256=before,
                origin_baselines=origin_baselines, archive_binding=archive_binding)
    return _translate_errors(validate)
