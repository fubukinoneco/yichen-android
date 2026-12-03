"""Bounded physical UTF-8 storage behind unchanged logical memory versions."""
from __future__ import annotations

import copy
import hashlib
import json

from xingshi_contracts import (
    INGEST_RENDERER_VERSION, MAX_TEXT_BYTES, PROJECTION_VERSION,
    XingshiIntegrityError, canonical_bytes,
)


SEGMENT_COMPONENT = "xingshi.formal.segments"
SEGMENT_VERSION = 1
# Preserve the existing archive's per-row material bound, not its 2 GiB total.
MAX_LOGICAL_FIELD_BYTES = 16 * 1024 * 1024
MAX_SEGMENT_COUNT = (MAX_LOGICAL_FIELD_BYTES + MAX_TEXT_BYTES - 4) // (MAX_TEXT_BYTES - 3)
MATERIAL_BUDGET_VERSION = 1
SEGMENT_TABLES = (
    "formal_memory_segment_manifests", "formal_memory_segment_chunks",
    "formal_memory_m01_segment_sources", "formal_memory_diagnostic_origins",
)
STORAGE_FIELDS = frozenset(("content", "context_json", "source_refs_json",
    "final_standard_information_json", "path_json", "source_identity_json",
    "body_parts_json", "relations_json", "status_report_json",
    "organizer_input_json", "m01_snapshot_json", "maintenance_proof_json"))
IMMUTABLE_FIELDS = frozenset(("context_json", "source_refs_json", "final_standard_information_json"))
_MARKER = "_android_memory_segments"
_TEXT_MARKER = "@android-memory-segments:"


class LogicalMemoryMaterialBudgetError(XingshiIntegrityError):
    code = "mobile.memory.logical_material_exceeds_budget"

    def __init__(self, message=None, *, diagnostic=None):
        super().__init__(message)
        self._diagnostic = copy.deepcopy(diagnostic)

    def diagnostic(self):
        return copy.deepcopy(self._diagnostic)


def m01_budget_source(entry, snapshot_bytes):
    return {"origin_m01_seq": entry.origin_m01_seq,
        "information_id": entry.information_id, "final_hash": entry.final_hash,
        "journal_content_hash": entry.journal_content_hash,
        "snapshot_sha256": hashlib.sha256(snapshot_bytes).hexdigest()}


def _chunk_spans(raw):
    offset = 0
    while offset < len(raw):
        end = min(offset + MAX_TEXT_BYTES, len(raw))
        while end < len(raw) and raw[end] & 0xC0 == 0x80:
            end -= 1
        yield offset, end
        offset = end


def _field_material(raw, segmented):
    chunks, largest = 0, 0
    if segmented:
        for offset, end in _chunk_spans(raw):
            chunks += 1
            largest = max(largest, end - offset)
    return {"logical_bytes": len(raw), "segmented": segmented,
        "chunk_count": chunks, "largest_chunk_bytes": largest}


def _segmented(field, text, raw, force=False):
    return bool(force or len(raw) > MAX_TEXT_BYTES
        or field == "content" and len(text) > 65536 or is_storage_marker(text))


def _material_diagnostic(*, budget, field, actual, source, field_bytes,
                         storage_fields, aggregate=None):
    return {"diagnostic_schema_version": 1,
        "code": LogicalMemoryMaterialBudgetError.code,
        "budget": budget, "field_name": field, "actual_bytes": actual,
        "limit_bytes": MAX_LOGICAL_FIELD_BYTES,
        "storage_budget_version": MATERIAL_BUDGET_VERSION,
        "segment_version": SEGMENT_VERSION, "projection_version": PROJECTION_VERSION,
        "renderer_version": INGEST_RENDERER_VERSION,
        "source": copy.deepcopy(source), "projection_aggregate_bytes": aggregate,
        "field_bytes": field_bytes, "physical_storage": {
            "max_chunk_bytes": MAX_TEXT_BYTES, "max_chunks_per_field": MAX_SEGMENT_COUNT,
            "fields": storage_fields}}


def _check_field_material(material, diagnostic):
    if material["logical_bytes"] > MAX_LOGICAL_FIELD_BYTES:
        raise LogicalMemoryMaterialBudgetError(diagnostic=diagnostic)
    if (material["chunk_count"] > MAX_SEGMENT_COUNT
            or material["largest_chunk_bytes"] > MAX_TEXT_BYTES):
        raise LogicalMemoryMaterialBudgetError(diagnostic={**diagnostic, "budget": "physical_chunks"})


def preflight_logical_bytes(raw, *, field, source=None, segmented=False):
    """Measure exact canonical/UTF-8 bytes, never an estimated source length."""
    material = _field_material(raw, segmented)
    diagnostic = _material_diagnostic(budget="logical_field", field=field,
        actual=len(raw), source=source, field_bytes={field: len(raw)},
        storage_fields={field: material})
    _check_field_material(material, diagnostic)
    return material


def preflight_memory_row(row, *, source=None):
    """The existing row cap counts ALL string columns, including body copies."""
    field_bytes, storage_fields = {}, {}
    for field, value in row.items():
        if not isinstance(value, str):
            continue
        raw = value.encode("utf-8")
        field_bytes[field] = len(raw)
        if field in STORAGE_FIELDS:
            storage_fields[field] = _field_material(raw, _segmented(field, value, raw))
    aggregate = sum(field_bytes.values())
    if source is None and "final_standard_information_json" in row:
        source = {"origin_m01_seq": row.get("origin_m01_seq"),
            "information_id": row.get("origin_m01_information_id"),
            "final_hash": row.get("origin_m01_final_hash"),
            "journal_content_hash": row.get("origin_m01_journal_content_hash"),
            "snapshot_sha256": hashlib.sha256(row["final_standard_information_json"].encode("utf-8")).hexdigest()}
    diagnostic = _material_diagnostic(budget="projection_aggregate", field=None,
        actual=aggregate, source=source, field_bytes=field_bytes,
        storage_fields=storage_fields, aggregate=aggregate)
    if aggregate > MAX_LOGICAL_FIELD_BYTES:
        raise LogicalMemoryMaterialBudgetError(diagnostic=diagnostic)
    for field, material in storage_fields.items():
        _check_field_material(material, {**diagnostic, "budget": "logical_field",
            "field_name": field, "actual_bytes": material["logical_bytes"]})
    return diagnostic

SEGMENT_DDL = (
    """CREATE TABLE formal_memory_segment_manifests (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        object_id TEXT NOT NULL CHECK(length(object_id) BETWEEN 1 AND 512),
        version_id TEXT NOT NULL CHECK(length(version_id) BETWEEN 1 AND 160),
        field_name TEXT NOT NULL CHECK(field_name IN ('content','context_json','source_refs_json','final_standard_information_json','path_json','source_identity_json','body_parts_json','relations_json','status_report_json','organizer_input_json','m01_snapshot_json','maintenance_proof_json')),
        representation TEXT NOT NULL CHECK(representation IN ('text','object','array')),
        byte_size INTEGER NOT NULL CHECK(byte_size>0), chunk_count INTEGER NOT NULL CHECK(chunk_count>0),
        sha256 TEXT NOT NULL CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
        manifest_json TEXT NOT NULL CHECK(json_valid(manifest_json) AND json_type(manifest_json)='object' AND length(CAST(manifest_json AS BLOB))<=4096),
        PRIMARY KEY(workspace_id,object_id,version_id,field_name))""",
    """CREATE TABLE formal_memory_segment_chunks (
        workspace_id TEXT NOT NULL, object_id TEXT NOT NULL, version_id TEXT NOT NULL, field_name TEXT NOT NULL,
        chunk_index INTEGER NOT NULL CHECK(chunk_index>=0), byte_offset INTEGER NOT NULL CHECK(byte_offset>=0),
        byte_size INTEGER NOT NULL CHECK(byte_size BETWEEN 1 AND 262144),
        sha256 TEXT NOT NULL CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
        content TEXT NOT NULL CHECK(length(CAST(content AS BLOB))=byte_size),
        PRIMARY KEY(workspace_id,object_id,version_id,field_name,chunk_index),
        UNIQUE(workspace_id,object_id,version_id,field_name,byte_offset),
        FOREIGN KEY(workspace_id,object_id,version_id,field_name) REFERENCES formal_memory_segment_manifests(workspace_id,object_id,version_id,field_name) ON DELETE RESTRICT)""",
    """CREATE TABLE formal_memory_m01_segment_sources (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        origin_m01_seq INTEGER NOT NULL CHECK(origin_m01_seq>0), information_id TEXT NOT NULL,
        final_hash TEXT NOT NULL CHECK(length(final_hash)=64 AND final_hash NOT GLOB '*[^0-9a-f]*'),
        journal_content_hash TEXT NOT NULL CHECK(length(journal_content_hash)=64 AND journal_content_hash NOT GLOB '*[^0-9a-f]*'),
        evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json) AND json_type(evidence_json)='object' AND length(CAST(evidence_json AS BLOB))<=262144),
        PRIMARY KEY(workspace_id,origin_m01_seq), UNIQUE(workspace_id,information_id))""",
    """CREATE TABLE formal_memory_diagnostic_origins (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT,
        origin_m01_seq INTEGER NOT NULL CHECK(origin_m01_seq>0), information_id TEXT NOT NULL,
        final_hash TEXT NOT NULL CHECK(length(final_hash)=64 AND final_hash NOT GLOB '*[^0-9a-f]*'),
        journal_content_hash TEXT NOT NULL CHECK(length(journal_content_hash)=64 AND journal_content_hash NOT GLOB '*[^0-9a-f]*'),
        snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64 AND snapshot_sha256 NOT GLOB '*[^0-9a-f]*'),
        experienced_at_unix_ms INTEGER NOT NULL CHECK(experienced_at_unix_ms>0),
        ingested_at_unix_ms INTEGER NOT NULL CHECK(ingested_at_unix_ms>0),
        reason TEXT NOT NULL CHECK(reason='typed_user_response_error'),
        source_evidence_json TEXT NOT NULL CHECK(json_valid(source_evidence_json) AND json_type(source_evidence_json)='object' AND length(CAST(source_evidence_json AS BLOB))<=262144),
        PRIMARY KEY(workspace_id,origin_m01_seq), UNIQUE(workspace_id,information_id))""",
)


def _reject():
    raise XingshiIntegrityError("mobile.memory.segments.integrity_failed")


def _key(workspace, object_id, version, field):
    if (type(field) is not str or field not in STORAGE_FIELDS
            or any(type(value) is not str or not 0 < len(value.encode("utf-8")) <= maximum
                for value, maximum in ((workspace, 160), (object_id, 512), (version, 160)))):
        _reject()
    return workspace, object_id, version, field


def _marker(manifest, port):
    value = {_MARKER: manifest}
    if manifest["representation"] == "text":
        return _TEXT_MARKER + canonical_bytes(value, port).decode("utf-8")
    if manifest["representation"] == "array":
        value = [value]
    return canonical_bytes(value, port).decode("utf-8")


def is_storage_marker(text):
    if isinstance(text, str) and text.startswith(_TEXT_MARKER):
        return True
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return False
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    return isinstance(value, dict) and set(value) == {_MARKER}


def store_field(connection, port, *, workspace, object_id, version, field,
                text, representation, force=False, budget_source=None):
    key = _key(workspace, object_id, version, field)
    raw = text.encode("utf-8")
    segmented = _segmented(field, text, raw, force)
    preflight_logical_bytes(raw, field=field, source=budget_source, segmented=segmented)
    if not segmented:
        return text
    chunks = []
    for offset, end in _chunk_spans(raw):
        content = raw[offset:end].decode("utf-8")
        chunks.append((offset, content, hashlib.sha256(raw[offset:end]).hexdigest()))
    manifest = {"schema_version": 1, "workspace_id": workspace, "object_id": object_id,
        "version_id": version, "field_name": field, "representation": representation,
        "byte_size": len(raw), "chunk_count": len(chunks), "sha256": hashlib.sha256(raw).hexdigest()}
    encoded = canonical_bytes(manifest, port).decode("utf-8")
    old = connection.execute("SELECT manifest_json FROM formal_memory_segment_manifests WHERE workspace_id=? AND object_id=? AND version_id=? AND field_name=?", key).fetchone()
    if old is not None:
        if old[0] != encoded or read_segments(connection, port, manifest) != text:
            _reject()
        return _marker(manifest, port)
    connection.execute("INSERT INTO formal_memory_segment_manifests VALUES (?,?,?,?,?,?,?,?,?)",
        (*key, representation, len(raw), len(chunks), manifest["sha256"], encoded))
    for index, (offset, content, digest) in enumerate(chunks):
        connection.execute("INSERT INTO formal_memory_segment_chunks VALUES (?,?,?,?,?,?,?,?,?)",
            (*key, index, offset, len(content.encode("utf-8")), digest, content))
    return _marker(manifest, port)


def read_segments(connection, port, manifest):
    return _read_verified_segments(connection, port, manifest)[0]


def read_segmented_snapshot(connection, port, manifest):
    text, snapshot, size, digest = _read_verified_segments(connection, port, manifest)
    if snapshot is None:
        # Preserve the original canonicalization of manifests stored as text.
        snapshot = json.loads(text)
        raw = canonical_bytes(snapshot, port)
        size, digest = len(raw), hashlib.sha256(raw).hexdigest()
    return snapshot, size, digest


def _read_verified_segments(connection, port, manifest):
    fields = {"schema_version", "workspace_id", "object_id", "version_id", "field_name",
        "representation", "byte_size", "chunk_count", "sha256"}
    if (not isinstance(manifest, dict) or set(manifest) != fields
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or type(manifest["representation"]) is not str or manifest["representation"] not in {"text", "object", "array"}
            or type(manifest["sha256"]) is not str or len(manifest["sha256"]) != 64):
        _reject()
    if (type(manifest["byte_size"]) is not int or not 0 < manifest["byte_size"] <= MAX_LOGICAL_FIELD_BYTES
            or type(manifest["chunk_count"]) is not int or not 0 < manifest["chunk_count"] <= MAX_SEGMENT_COUNT):
        _reject()
    key = _key(manifest["workspace_id"], manifest["object_id"], manifest["version_id"], manifest["field_name"])
    row = connection.execute("SELECT * FROM formal_memory_segment_manifests WHERE workspace_id=? AND object_id=? AND version_id=? AND field_name=?", key).fetchone()
    if row is None or json.loads(row["manifest_json"]) != manifest:
        _reject()
    for name in ("representation", "byte_size", "chunk_count", "sha256"):
        if row[name] != manifest[name]:
            _reject()
    totals = connection.execute("SELECT COUNT(*),SUM(byte_size),MIN(byte_size),MAX(byte_size) FROM formal_memory_segment_chunks WHERE workspace_id=? AND object_id=? AND version_id=? AND field_name=?", key).fetchone()
    if (totals[0] != manifest["chunk_count"] or totals[1] != manifest["byte_size"]
            or totals[2] is None or totals[2] <= 0 or totals[3] > MAX_TEXT_BYTES):
        _reject()
    chunks = connection.execute("SELECT * FROM formal_memory_segment_chunks WHERE workspace_id=? AND object_id=? AND version_id=? AND field_name=? ORDER BY chunk_index", key)
    offset, digest, texts = 0, hashlib.sha256(), []
    for index, chunk in enumerate(chunks):
        raw = chunk["content"].encode("utf-8")
        if (any(type(chunk[name]) is not int for name in ("chunk_index", "byte_offset", "byte_size"))
                or chunk["chunk_index"] != index or chunk["byte_offset"] != offset
                or not 0 < len(raw) <= MAX_TEXT_BYTES or chunk["byte_size"] != len(raw)
                or index < manifest["chunk_count"] - 1 and len(raw) < MAX_TEXT_BYTES - 3
                or chunk["sha256"] != hashlib.sha256(raw).hexdigest()):
            _reject()
        digest.update(raw)
        offset += len(raw)
        texts.append(chunk["content"])
    sha256 = digest.hexdigest()
    if offset != manifest["byte_size"] or sha256 != manifest["sha256"]:
        _reject()
    text = "".join(texts)
    value = None
    if manifest["representation"] != "text":
        try:
            value = json.loads(text)
        except ValueError:
            _reject()
        expected = dict if manifest["representation"] == "object" else list
        if not isinstance(value, expected) or canonical_bytes(value, port).decode("utf-8") != text:
            _reject()
    return text, value, offset, sha256


def restore_field(connection, port, *, workspace, object_id, version, field, text, literal=False):
    key = _key(workspace, object_id, version, field)
    row = connection.execute("SELECT manifest_json FROM formal_memory_segment_manifests WHERE workspace_id=? AND object_id=? AND version_id=? AND field_name=?", key).fetchone()
    if row is None:
        if is_storage_marker(text) and not literal:
            _reject()
        return text
    manifest = json.loads(row[0])
    if text != _marker(manifest, port):
        _reject()
    return read_segments(connection, port, manifest)


def memory_version(row, field):
    return ("source:" + str(row["origin_m01_seq"]) if field in IMMUTABLE_FIELDS
        else "input:" + str(row["revision"]))


def store_memory_row(connection, port, row):
    preflight_memory_row(row)
    result = dict(row)
    for field in STORAGE_FIELDS - {"organizer_input_json", "m01_snapshot_json", "maintenance_proof_json"}:
        if result.get(field) is None:
            continue
        representation = "text" if field == "content" else "array" if field in {"source_refs_json", "body_parts_json", "relations_json"} else "object"
        result[field] = store_field(connection, port, workspace=row["workspace_id"], object_id=row["canonical_memory_id"],
            version=memory_version(row, field), field=field, text=result[field], representation=representation)
    return result


def legacy_content_literal(row, port):
    """A reserved-looking old body is literal only with its exact M01 proof."""
    try:
        from xingshi_contracts import M01Entry
        from xingshi_projection import prepare_entry
        snapshot = json.loads(row["final_standard_information_json"])
        original = M01Entry(row["origin_m01_seq"], row["origin_m01_information_id"],
            row["origin_m01_final_hash"], row["origin_m01_journal_content_hash"], snapshot)
        return prepare_entry(original, port).content == row["content"]
    except (ValueError, KeyError, TypeError, RuntimeError):
        return False


def restore_memory_row(connection, port, row):
    if row is None:
        return None
    result = dict(row)
    material = 0
    for field in STORAGE_FIELDS - {"organizer_input_json", "m01_snapshot_json", "maintenance_proof_json"}:
        if result.get(field) is None:
            continue
        key = _key(row["workspace_id"], row["canonical_memory_id"], memory_version(row, field), field)
        manifest = connection.execute("SELECT byte_size FROM formal_memory_segment_manifests WHERE workspace_id=? AND object_id=? AND version_id=? AND field_name=?", key).fetchone()
        material += manifest[0] if manifest is not None else len(result[field].encode("utf-8"))
    if material > MAX_LOGICAL_FIELD_BYTES:
        raise LogicalMemoryMaterialBudgetError()
    for field in STORAGE_FIELDS - {"organizer_input_json", "m01_snapshot_json", "maintenance_proof_json"}:
        if result.get(field) is None:
            continue
        literal = (field == "content" and is_storage_marker(result[field])
            and legacy_content_literal(row, port))
        result[field] = restore_field(connection, port, workspace=row["workspace_id"], object_id=row["canonical_memory_id"],
            version=memory_version(row, field), field=field, text=result[field], literal=literal)
    return result


def segment_origin_range(connection, workspace):
    exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='formal_memory_diagnostic_origins'").fetchone()
    source = "SELECT origin_m01_seq FROM formal_memory_m01_origins WHERE workspace_id=?"
    params = (workspace,)
    if exists is not None:
        source += " UNION ALL SELECT origin_m01_seq FROM formal_memory_diagnostic_origins WHERE workspace_id=?"
        params += (workspace,)
    row = connection.execute("SELECT MIN(origin_m01_seq),MAX(origin_m01_seq),COUNT(*),COUNT(DISTINCT origin_m01_seq) FROM (" + source + ")", params).fetchone()
    if row[2] != row[3]:
        _reject()
    return row[0], row[1], row[2]


def validate_diagnostic_origins(connection, canonical_port, workspace):
    from mobile_information_journal import diagnostic_only, verify_m01_source_proof
    from xingshi_projection import timestamp_millis
    for row in connection.execute("SELECT * FROM formal_memory_diagnostic_origins WHERE workspace_id=?", (workspace,)):
        source = connection.execute("SELECT * FROM formal_memory_m01_segment_sources WHERE workspace_id=? AND origin_m01_seq=?", (workspace, row["origin_m01_seq"])).fetchone()
        if (source is None or source["information_id"] != row["information_id"] or source["final_hash"] != row["final_hash"]
                or source["journal_content_hash"] != row["journal_content_hash"] or source["evidence_json"] != row["source_evidence_json"]
                or row["reason"] != "typed_user_response_error"):
            _reject()
        snapshot, snapshot_sha256 = verify_m01_source_proof(connection, canonical_port, workspace, json.loads(row["source_evidence_json"]),
            expected_sequence=row["origin_m01_seq"], expected_information_id=row["information_id"],
            expected_final_hash=row["final_hash"], expected_journal_hash=row["journal_content_hash"])
        if not diagnostic_only(snapshot):
            _reject()
        if snapshot_sha256 is None:
            snapshot_sha256 = hashlib.sha256(canonical_bytes(snapshot, canonical_port)).hexdigest()
        if (snapshot_sha256 != row["snapshot_sha256"]
                or timestamp_millis(snapshot.get("sent_at") or snapshot.get("observed_at")) != row["experienced_at_unix_ms"]):
            _reject()


def logical_field_expression(field):
    if field not in STORAGE_FIELDS:
        return field
    return "xingshi_memory_field(workspace_id,canonical_memory_id,origin_m01_seq,revision,'" + field + "'," + field + ")"


def validate_segment_storage(connection, canonical_port):
    """Archive closure only; the caller owns identity and transaction authority."""
    present = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    available = present & set(SEGMENT_TABLES)
    if not available:
        for table, fields in (("formal_memory_records", STORAGE_FIELDS - {"organizer_input_json", "m01_snapshot_json", "maintenance_proof_json"}),
                              ("formal_memory_organizer_inputs", {"organizer_input_json"})):
            if table in present:
                for row in connection.execute("SELECT * FROM " + table):
                    if any(is_storage_marker(row[field]) and not (
                            table == "formal_memory_records" and field == "content"
                            and legacy_content_literal(row, canonical_port))
                            for field in fields if field in row.keys()):
                        _reject()
        return
    if available != set(SEGMENT_TABLES):
        _reject()
    for row in connection.execute("SELECT manifest_json FROM formal_memory_segment_manifests"):
        read_segments(connection, canonical_port, json.loads(row[0]))
    for row in connection.execute("SELECT * FROM formal_memory_records"):
        restore_memory_row(connection, canonical_port, row)
    for row in connection.execute("SELECT * FROM formal_memory_organizer_inputs"):
        restore_field(connection, canonical_port, workspace=row["workspace_id"], object_id=row["canonical_memory_id"],
            version="input:" + str(row["input_revision"]), field="organizer_input_json", text=row["organizer_input_json"])
    if "xingshi_memory_maintenance_proofs" in present:
        for row in connection.execute("SELECT * FROM xingshi_memory_maintenance_proofs"):
            restore_field(connection, canonical_port, workspace=row["workspace_id"], object_id=row["canonical_memory_id"],
                version="input:" + str(row["revision"]), field="maintenance_proof_json", text=row["proof_json"])
    from mobile_information_journal import verify_m01_source, diagnostic_only
    for row in connection.execute("SELECT workspace_id FROM formal_memory_source_bindings"):
        validate_diagnostic_origins(connection, canonical_port, row[0])
    for table, field in (("formal_memory_m01_segment_sources", "evidence_json"), ("formal_memory_diagnostic_origins", "source_evidence_json")):
        for row in connection.execute("SELECT * FROM " + table):
            snapshot = verify_m01_source(connection, canonical_port, row["workspace_id"], json.loads(row[field]),
                expected_sequence=row["origin_m01_seq"], expected_information_id=row["information_id"],
                expected_final_hash=row["final_hash"], expected_journal_hash=row["journal_content_hash"])
            if table == "formal_memory_diagnostic_origins" and (not diagnostic_only(snapshot)
                    or hashlib.sha256(canonical_bytes(snapshot, canonical_port)).hexdigest() != row["snapshot_sha256"]):
                _reject()
            if table == "formal_memory_m01_segment_sources":
                origin = connection.execute("SELECT information_id,final_hash,journal_content_hash FROM formal_memory_m01_origins WHERE workspace_id=? AND origin_m01_seq=? UNION ALL SELECT information_id,final_hash,journal_content_hash FROM formal_memory_diagnostic_origins WHERE workspace_id=? AND origin_m01_seq=?", (row["workspace_id"], row["origin_m01_seq"], row["workspace_id"], row["origin_m01_seq"])).fetchall()
                if len(origin) != 1 or tuple(origin[0]) != (row["information_id"], row["final_hash"], row["journal_content_hash"]):
                    _reject()
