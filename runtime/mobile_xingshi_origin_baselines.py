"""Strict origin heads for already-verified Android archive/namespace bindings.

These helpers do not authenticate a signature or grant DATA access. Callers
must first verify the original native binding and retain its source identities.
The flat mapping is metadata, not a replacement for source-local M01 sequences.
"""
from collections.abc import Mapping
from types import MappingProxyType

from xingshi_contracts import (
    XingshiIntegrityError, XingshiInvalidRequest, checked_int, checked_text,
)


MAX_BASELINE_SOURCES = 65


class OriginBaselineError(XingshiIntegrityError):
    def __init__(self, code):
        self.code = "mobile.xingshi_baselines." + code
        super().__init__(self.code)


def _reject(code):
    raise OriginBaselineError(code)


def _sources(values):
    if not isinstance(values, Mapping) or not 1 <= len(values) <= MAX_BASELINE_SOURCES:
        _reject("source_mapping_invalid")
    try:
        return {checked_text(workspace): checked_text(source) for workspace, source in values.items()}
    except XingshiInvalidRequest:
        _reject("source_mapping_invalid")


def _decode(binding, sources, legacy):
    if type(binding) is not dict or type(binding.get("version")) is not int:
        _reject("binding_version_invalid")
    if binding["version"] == 1:
        if "m01_origin_baselines" in binding:
            _reject("legacy_mapping_present")
        return MappingProxyType(dict(legacy))
    if binding["version"] != 2:
        _reject("binding_version_unsupported")
    rows = binding.get("m01_origin_baselines")
    if type(rows) is not list or not 1 <= len(rows) <= MAX_BASELINE_SOURCES:
        _reject("signed_mapping_invalid")
    pairs, baselines = [], {}
    for row in rows:
        if type(row) is not dict or set(row) != {"workspace_id", "source_scope_id", "origin_m01_baseline"}:
            _reject("signed_mapping_invalid")
        try:
            workspace = checked_text(row["workspace_id"])
            source = checked_text(row["source_scope_id"])
            baseline = checked_int(row["origin_m01_baseline"])
        except XingshiInvalidRequest:
            _reject("signed_mapping_invalid")
        if workspace in baselines:
            _reject("signed_mapping_duplicate")
        if sources.get(workspace) != source:
            _reject("signed_mapping_source_mismatch")
        pairs.append((workspace, source))
        baselines[workspace] = baseline
    if pairs != sorted(pairs) or set(baselines) != set(sources):
        _reject("signed_mapping_source_mismatch")
    return MappingProxyType(baselines)


def archive_origin_baselines(binding, source_scopes):
    """Decode native-verified archive metadata against actual private SQL scopes.

    Version one retains the original strict zero-origin profile. A signed head
    is never interpreted as a missing baseline, including for an empty source.
    """
    sources = _sources(source_scopes)
    if type(binding) is not dict:
        _reject("archive_source_mismatch")
    try:
        workspace = checked_text(binding["source_workspace_id"])
        source = checked_text(binding["source_scope_id"])
    except (KeyError, XingshiInvalidRequest):
        _reject("archive_source_mismatch")
    if sources.get(workspace) != source:
        _reject("archive_source_mismatch")
    baselines = _decode(binding, sources, {workspace: 0 for workspace in sources})
    try:
        head = checked_int(binding["source_m01_watermark"])
    except (KeyError, XingshiInvalidRequest):
        _reject("archive_source_head_invalid")
    if head < baselines[workspace]:
        _reject("archive_source_head_invalid")
    return baselines


def namespace_origin_baselines(binding):
    """Decode a native-verified certificate's complete, flat source mapping."""
    if type(binding) is not dict or type(binding.get("historical_scopes")) is not list:
        _reject("namespace_sources_invalid")
    historical = binding["historical_scopes"]
    if not 1 <= len(historical) < MAX_BASELINE_SOURCES:
        _reject("namespace_sources_invalid")
    sources = {}
    try:
        for row in historical:
            if type(row) is not dict or set(row) != {"workspace_id", "source_scope_id", "cognition_epoch"}:
                _reject("namespace_sources_invalid")
            workspace, source = checked_text(row["workspace_id"]), checked_text(row["source_scope_id"])
            if workspace in sources:
                _reject("namespace_sources_invalid")
            checked_int(row["cognition_epoch"])
            sources[workspace] = source
        workspace = checked_text(binding["write_workspace_id"])
        source = checked_text(binding["target_source_scope_id"])
        baseline = checked_int(binding["target_m01_watermark"])
    except (KeyError, XingshiInvalidRequest):
        _reject("namespace_sources_invalid")
    if workspace in sources:
        _reject("namespace_sources_invalid")
    sources[workspace] = source
    sources = _sources(sources)
    legacy = {key: 0 for key in sources}
    legacy[workspace] = baseline
    baselines = _decode(binding, sources, legacy)
    if baselines[workspace] != baseline:
        _reject("namespace_current_baseline_mismatch")
    return baselines


def verified_m01_heads(connection, workspace, *, origin_baseline, canonical_port=None):
    """Read the caller's existing transaction; never BEGIN or modify SQLite."""
    try:
        checked_text(workspace)
        baseline = checked_int(origin_baseline)
    except XingshiInvalidRequest:
        _reject("origin_baseline_invalid")
    from mobile_memory_segments import segment_origin_range
    origins = segment_origin_range(connection, workspace)
    has_diagnostics = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='formal_memory_diagnostic_origins'").fetchone()
    if has_diagnostics is not None and connection.execute("SELECT 1 FROM formal_memory_diagnostic_origins WHERE workspace_id=? LIMIT 1", (workspace,)).fetchone() is not None:
        if canonical_port is None:
            raise XingshiIntegrityError("mobile.memory.diagnostic_canonical_authority_unavailable")
        from mobile_memory_segments import validate_diagnostic_origins
        validate_diagnostic_origins(connection, canonical_port, workspace)
    origin_head = connection.execute(
        "SELECT highest_contiguous_origin_m01_seq FROM formal_memory_m01_watermarks WHERE workspace_id=?",
        (workspace,)).fetchone()
    inputs = connection.execute(
        "SELECT MIN(organizer_input_seq),MAX(organizer_input_seq),COUNT(*) "
        "FROM formal_memory_organizer_inputs WHERE workspace_id=?", (workspace,)).fetchone()
    input_head = connection.execute(
        "SELECT highest_contiguous_organizer_input_seq FROM formal_memory_organizer_commit_heads WHERE workspace_id=?",
        (workspace,)).fetchone()
    if (origin_head is None or input_head is None
            or origin_head[0] != baseline + origins[2]
            or (origins[2] and (origins[0] != baseline + 1 or origins[1] != origin_head[0]))
            or input_head[0] != inputs[2]
            or (inputs[2] and (inputs[0] != 1 or inputs[1] != input_head[0]))):
        raise XingshiIntegrityError("xingshi.formal.committed_head_mismatch")
    return origin_head[0], input_head[0]
