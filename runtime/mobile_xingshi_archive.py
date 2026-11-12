"""Android cognition archive framing, not an authority or a restore executor.

Callers must obtain password authority and offline snapshots before export.
Validation here proves the container, not the semantic validity of memory
receipts or permission to overwrite a live store. No package SQL is executed.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import sqlite3
import zipfile
from pathlib import Path

from mobile_memory_segments import SEGMENT_COMPONENT, SEGMENT_TABLES, SEGMENT_VERSION
from mobile_business_contract_migration import COMPONENT as BUSINESS_CONTRACT_COMPONENT, VERSION as BUSINESS_CONTRACT_VERSION
from mobile_business_mutation_receipts import (
    COMPONENT as RECEIPT_COMPONENT, TABLE as RECEIPT_TABLE, VERSION as RECEIPT_VERSION,
)


FORMAT = "yichen.xingshi.full"
VERSION = 1
MANIFEST_LIMIT = 256 * 1024
ROW_LIMIT = 16 * 1024 * 1024
TOTAL_LIMIT = 2 * 1024 * 1024 * 1024
ARCHIVE_LIMIT = 512 * 1024 * 1024
TABLES = {
    "formal": (
        "formal_memory_source_bindings", "formal_settings",
        "formal_memory_m01_watermarks", "formal_memory_organizer_commit_heads",
        "formal_memory_local_date_ordinals", "formal_memory_identity_registry",
        "formal_memory_identity_aliases", "formal_memory_records",
        "formal_memory_m01_origins", "formal_memory_source_receipts",
        "formal_memory_organizer_inputs", "formal_memory_revisions",
        "xingshi_memory_maintenance_proofs", "event_records", "cognition_records",
        "temporary_knowledge_records", "relationship_records", "social_organizations",
        "weekly_journals", "monthly_journals", "yearly_journals",
        "cognition_revision_ledger", "relationship_person_identity_registry",
        "social_organization_memberships", "cognition_workspace_epochs",
        "formal_runs", "formal_period_heads", "formal_steps", "formal_barriers",
        "formal_source_bindings", "formal_run_input_manifests",
        "formal_run_input_manifest_members", "formal_run_input_consumptions",
        "formal_run_source_activations", "commit_receipts", "run_receipts",
        "xingshi_formal_executions", "xingshi_formal_candidates",
        "formal_staged_commit_payloads", "xingshi_job_queue",
    ),
    "notebook": (
        "schema_meta", "thread_ledger_containers", "thread_ledger_tasks",
        "thread_ledger_tombstones", "active_note_fields", "active_note_field_revisions",
        "notebook_backup_change_log", "notebook_backup_cursors",
        "active_note_reflection_executions", "active_note_reflection_reviews",
        "active_note_reflection_governance",
    ),
}
LEGACY_TABLES = {domain: names for domain, names in TABLES.items()}
TABLES = {**TABLES, "formal": (*TABLES["formal"], *SEGMENT_TABLES)}
PRE_MUTATION_HISTORY_TABLES = {domain: names for domain, names in TABLES.items()}
TABLES = {**TABLES, "formal": (*TABLES["formal"], "backup_change_ledger")}
PRE_BUSINESS_RECEIPT_TABLES = {domain: names for domain, names in TABLES.items()}
TABLES = {**TABLES, "formal": (*TABLES["formal"], RECEIPT_TABLE)}

HISTORY_ONLY = frozenset({"xingshi_formal_executions", "xingshi_formal_candidates",
                         "formal_staged_commit_payloads", "xingshi_job_queue"})
COMPONENT_VERSIONS = {"formal_memory": 1, "xingshi.jobs": 1,
                      "xingshi.formal.business": 3, "xingshi.formal.maintenance": 1,
                      SEGMENT_COMPONENT: SEGMENT_VERSION,
                      BUSINESS_CONTRACT_COMPONENT: BUSINESS_CONTRACT_VERSION,
                      RECEIPT_COMPONENT: RECEIPT_VERSION}


class CognitionArchiveError(ValueError):
    def __init__(self, code):
        self.code = "mobile.xingshi_archive." + code
        super().__init__(self.code)


def _reject(code):
    raise CognitionArchiveError(code)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"), sort_keys=True).encode("utf-8")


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
                          parse_constant=lambda _: _reject("nonfinite_number"))
    except CognitionArchiveError:
        raise
    except (UnicodeError, ValueError, RecursionError) as error:
        raise CognitionArchiveError("invalid_json") from error


def _cell(value):
    if isinstance(value, bytes):
        return {"blob": base64.b64encode(value).decode("ascii")}
    if value is None or type(value) in (str, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    _reject("invalid_cell")


def decode_cell(value):
    if isinstance(value, dict) and set(value) == {"blob"} and type(value["blob"]) is str:
        try:
            return base64.b64decode(value["blob"], validate=True)
        except ValueError as error:
            raise CognitionArchiveError("invalid_blob") from error
    if value is None or type(value) in (str, int):
        if type(value) is int and not -(1 << 63) <= value < (1 << 63):
            _reject("invalid_cell")
        return value
    if type(value) is float and math.isfinite(value):
        return value
    _reject("invalid_cell")


def _path(domain, table):
    return domain + "/" + table + ".jsonl"


def write_archive(destination: Path, snapshots: dict[str, sqlite3.Connection], *,
                  formal_person_id: str, source_workspace_id: str):
    """Write once from caller-owned consistent, offline SQLite snapshots.

    Original JSON, signatures and provenance stay verbatim SQLite TEXT cells.
    Missing lazy schemas are explicit absent entries, never silently dropped.
    """
    if set(snapshots) != set(TABLES) or not formal_person_id or not source_workspace_id:
        _reject("snapshot_invalid")
    descriptors, total = [], 0
    destination = Path(destination)
    created = False
    try:
        with destination.open("xb") as output:
            created = True
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED,
                                 compresslevel=1, allowZip64=True) as archive:
                for domain, names in TABLES.items():
                    connection = snapshots[domain]
                    for table in names:
                        columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
                        descriptor = {"domain": domain, "table": table, "columns": columns,
                                      "rows": 0, "bytes": 0, "sha256": None,
                                      "mode": "historical_only" if table in HISTORY_ONLY else "cognition"}
                        if columns:
                            digest = hashlib.sha256()
                            with archive.open(_path(domain, table), "w", force_zip64=True) as part:
                                cursor = connection.execute(f'SELECT * FROM "{table}"')
                                for row in cursor:
                                    encoded = _json([_cell(cell) for cell in row]) + b"\n"
                                    if len(encoded) > ROW_LIMIT:
                                        _reject("row_too_large")
                                    total += len(encoded)
                                    if total > TOTAL_LIMIT:
                                        _reject("archive_too_large")
                                    part.write(encoded)
                                    digest.update(encoded)
                                    descriptor["rows"] += 1
                                    descriptor["bytes"] += len(encoded)
                            descriptor["sha256"] = digest.hexdigest()
                        descriptors.append(descriptor)
                source = snapshots["formal"]
                has_versions = source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='xingshi_schema_versions'").fetchone()
                versions = {} if not has_versions else {
                    name: version for name, version in source.execute("SELECT component,version FROM xingshi_schema_versions")
                    if name in COMPONENT_VERSIONS}
                if any(COMPONENT_VERSIONS[name] != version for name, version in versions.items()):
                    _reject("component_version_unsupported")
                manifest = {"format": FORMAT, "version": VERSION, "components": versions,
                            "formal_person_id": formal_person_id,
                            "source_workspace_id": source_workspace_id,
                            "tables": descriptors}
                encoded = _json(manifest)
                if len(encoded) > MANIFEST_LIMIT:
                    _reject("manifest_too_large")
                archive.writestr("manifest.json", encoded)
            if output.tell() > ARCHIVE_LIMIT:
                _reject("archive_too_large")
        return manifest
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise


def validate_archive(source: Path, *, formal_person_id: str):
    """One streaming framing pass. Does not extract files or modify any DB."""
    source = Path(source)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > ARCHIVE_LIMIT:
        _reject("archive_invalid")
    try:
        with zipfile.ZipFile(source, "r") as archive:
            infos = archive.infolist()
            inventory = {info.filename: info for info in infos}
            if (len(inventory) != len(infos) or len(infos) > sum(map(len, TABLES.values())) + 1
                    or "manifest.json" not in inventory):
                _reject("inventory_invalid")
            info = inventory["manifest.json"]
            if info.file_size > MANIFEST_LIMIT:
                _reject("manifest_too_large")
            with archive.open(info) as stream:
                raw = stream.read(MANIFEST_LIMIT + 1)
            if len(raw) > MANIFEST_LIMIT:
                _reject("manifest_too_large")
            manifest = _parse(raw)
            fields = {"format", "version", "components", "formal_person_id", "source_workspace_id", "tables"}
            if (type(manifest) is not dict or set(manifest) != fields or manifest["format"] != FORMAT
                    or type(manifest["version"]) is not int or manifest["version"] != VERSION
                    or type(manifest["source_workspace_id"]) is not str or not manifest["source_workspace_id"]):
                _reject("manifest_invalid")
            versions = manifest["components"]
            if (type(versions) is not dict or set(versions) - set(COMPONENT_VERSIONS)
                    or any(type(value) is not int or value != COMPONENT_VERSIONS[name]
                           for name, value in versions.items())):
                _reject("component_version_unsupported")
            if manifest["formal_person_id"] != formal_person_id:
                _reject("identity_mismatch")
            expected = [(domain, table) for domain, names in TABLES.items() for table in names]
            parts = manifest["tables"]
            legacy = [(domain, table) for domain, names in LEGACY_TABLES.items() for table in names]
            previous = [(domain, table) for domain, names in PRE_MUTATION_HISTORY_TABLES.items() for table in names]
            pre_receipts = [(domain, table) for domain, names in PRE_BUSINESS_RECEIPT_TABLES.items() for table in names]
            if type(parts) is list and len(parts) == len(pre_receipts) and RECEIPT_COMPONENT not in versions:
                expected = pre_receipts
            if type(parts) is list and len(parts) == len(previous):
                expected = previous
            if type(parts) is list and len(parts) == len(legacy) and SEGMENT_COMPONENT not in versions:
                expected = legacy
            if type(parts) is not list or len(parts) != len(expected):
                _reject("table_inventory_invalid")
            names, total = {"manifest.json"}, 0
            for descriptor, (domain, table) in zip(parts, expected):
                if (type(descriptor) is not dict or set(descriptor) !=
                        {"domain", "table", "columns", "rows", "bytes", "sha256", "mode"}
                        or descriptor["domain"] != domain or descriptor["table"] != table
                        or descriptor["mode"] != ("historical_only" if table in HISTORY_ONLY else "cognition")):
                    _reject("table_inventory_invalid")
                columns, count, size, digest = (descriptor[key] for key in ("columns", "rows", "bytes", "sha256"))
                if (type(columns) is not list or len(columns) > 128
                        or any(type(column) is not str or not column.isidentifier() for column in columns)
                        or len(set(columns)) != len(columns)
                        or type(count) is not int or count < 0 or type(size) is not int or not 0 <= size <= TOTAL_LIMIT):
                    _reject("table_descriptor_invalid")
                if not columns:
                    if count != 0 or size != 0 or digest is not None:
                        _reject("absent_table_invalid")
                    continue
                name = _path(domain, table)
                names.add(name)
                if (name not in inventory or inventory[name].file_size != size
                        or type(digest) is not str or len(digest) != 64
                        or any(ch not in "0123456789abcdef" for ch in digest)):
                    _reject("table_descriptor_invalid")
                actual_count, actual_size, actual_digest = 0, 0, hashlib.sha256()
                with archive.open(name) as stream:
                    while row := stream.readline(ROW_LIMIT + 1):
                        if len(row) > ROW_LIMIT or not row.endswith(b"\n"):
                            _reject("row_too_large_or_truncated")
                        actual_size += len(row)
                        total += len(row)
                        if actual_size > size or total > TOTAL_LIMIT:
                            _reject("archive_too_large")
                        cells = _parse(row)
                        if type(cells) is not list or len(cells) != len(columns):
                            _reject("row_invalid")
                        for cell in cells:
                            decode_cell(cell)
                        actual_count += 1
                        actual_digest.update(row)
                if actual_count != count or actual_size != size or actual_digest.hexdigest() != digest:
                    _reject("table_integrity_failed")
            if set(inventory) != names:
                _reject("inventory_invalid")
            return manifest
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as error:
        raise CognitionArchiveError("archive_invalid") from error
