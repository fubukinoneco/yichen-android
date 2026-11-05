"""Current Android framework policy; old invocation records remain history."""
from __future__ import annotations

import json
import hashlib
import re
import uuid
from dataclasses import asdict


CURRENT_FORMAL_POLICY_VERSION = 3
_READABLE_MANAGED_POLICY_VERSIONS = frozenset({2, CURRENT_FORMAL_POLICY_VERSION})
_TABLES = ("mobile_formal_manual_invocations", "mobile_formal_automatic_invocations")


def current_framework_graph():
    # Original packaged graph, not an old device's governed/runtime rule head.
    from core.beichen_hub.xingshi_graph.design_store import (
        _current_formal_draft, _current_formal_published_graph,
    )
    return _current_formal_published_graph(_current_formal_draft())


class MobileFormalPolicyError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def formal_job_id(run_id):
    match = re.fullmatch(r"(manual|scheduled)_run_([0-9a-f]{32})", run_id)
    if match is None:
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_binding_invalid")
    prefix, key = match.groups()
    return "xjob_" + uuid.uuid5(uuid.NAMESPACE_URL,
        "yichen.android.formal\0" + prefix + "\0" + key).hex


def current_policy_record(business, scope, formal_run_id):
    """Read the exact durable invocation, never infer a policy from its prefix."""
    with business._transaction(scope, "manual_read", write=False) as db:
        return current_policy_record_in_transaction(business, scope, db, formal_run_id)


def current_policy_record_in_transaction(business, scope, db, formal_run_id):
    return _policy_record_in_transaction(business, scope, db, formal_run_id, historical=False)


def historical_policy_record(business, scope, formal_run_id):
    """Prove old invocation ownership for read/stop, not execution adoption."""
    with business._transaction(scope, "manual_read", write=False) as db:
        return historical_policy_record_in_transaction(business, scope, db, formal_run_id)


def historical_policy_record_in_transaction(business, scope, db, formal_run_id):
    return _policy_record_in_transaction(business, scope, db, formal_run_id, historical=True)


def _policy_record_in_transaction(business, scope, db, formal_run_id, *, historical, unsubmitted_legacy=False):
    """Same authorization/row proof, with an owned single-read binding snapshot."""
    context = business._verification_context(db, scope)
    if context is None or db is not business.database._connection:
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_read_scope_invalid")
    business._authorize(scope, "manual_read")
    run = business._run(db, scope, formal_run_id)
    tables = {row["name"]: row["type"] for row in db.execute(
        "SELECT name,type FROM sqlite_master WHERE name IN (?,?)", _TABLES)}
    if any(value != "table" for value in tables.values()):
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_binding_invalid")
    rows = [(table, db.execute(
        f"SELECT run_id,record_json,revision FROM {table} WHERE workspace_id=? AND run_id=?",
        (scope.workspace_id, formal_run_id)).fetchone()) for table in _TABLES if table in tables]
    found = [(table, row) for table, row in rows if row is not None]
    if not found:
        return None
    if len(found) != 1:
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_binding_invalid")
    table, row = found[0]
    record = json.loads(row["record_json"])
    if (record.get("run_id") != formal_run_id or record.get("revision") != row["revision"]
            or record.get("job_id") != run["job_id"]):
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_binding_invalid")
    version = record.get("managed_policy_version")
    if version is None:
        if not unsubmitted_legacy:
            return None
        job, _ = business.jobs._load(db, scope, run["job_id"])
        from xingshi_business_contracts import BUSINESS_STEP
        model_steps = [step for step in job["steps"]
            if step["operation"] == "xingshi.formal." + BUSINESS_STEP[run["task_kind"]]]
        if (record.get("ticket") is not None or record.get("dispatch_state") not in {"not_submitted", "local_failed"}
                or len(model_steps) != 1 or model_steps[0]["state"] not in {"pending", "cancelled"}
                or model_steps[0]["attempt"] != 0 or record.get("output_ref") is not None
                or record.get("output_sha256") is not None or record.get("commit") is not None
                or db.execute("SELECT 1 FROM xingshi_formal_executions WHERE workspace_id=? AND formal_run_id=? LIMIT 1",
                    (scope.workspace_id, formal_run_id)).fetchone() is not None):
            raise MobileFormalPolicyError("xingshi.formal.managed_policy_upgrade_required")
    supported = _READABLE_MANAGED_POLICY_VERSIONS if historical else {CURRENT_FORMAL_POLICY_VERSION}
    if version is not None and (type(version) is not int or version not in supported):
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_unsupported")
    scheduled = table == _TABLES[1]
    if (scheduled != (record.get("trigger_kind", "manual") == "scheduled")
            or scheduled != (run["trigger_kind"] == "scheduled")
            or run["job_id"] != formal_job_id(formal_run_id)):
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_binding_invalid")
    key = (_policy_record_in_transaction, scope, CURRENT_FORMAL_POLICY_VERSION)
    binding = context["authorities"].get(key)
    if binding is None:
        from core.beichen_hub.xingshi_graph.formal_analysis import formal_binding_snapshot
        binding = formal_binding_snapshot(current_framework_graph())
        context["authorities"][key] = binding
    if any(run.get(field) != binding[field] for field in (
            "graph_id", "graph_hash", "binding_version", "prompt_bundle_hash", "output_contract_version")):
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_binding_invalid")
    return record


def require_current_policy(business, scope, formal_run_id):
    record = current_policy_record(business, scope, formal_run_id)
    if record is None:
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_upgrade_required")
    return record


def require_terminal_policy(business, scope, formal_run_id):
    """Only supported durable managed identities may retire; never upgrade."""
    with business._transaction(scope, "manual_read", write=False) as db:
        record = _policy_record_in_transaction(business, scope, db, formal_run_id,
            historical=True, unsubmitted_legacy=True)
    if record is None:
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_upgrade_required")
    return record


def readonly_page_proof_digest(business, scope, db, run_ids):
    """Full owned values, not a revision/SHA-index substitute for validation."""
    context = business._verification_context(db, scope)
    if context is None or db is not business.database._connection:
        raise MobileFormalPolicyError("xingshi.formal.managed_policy_read_scope_invalid")
    business._authorize(scope, "manual_read")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    rows = []
    for run_id in run_ids:
        business._authorize(scope, "manual_read")
        run = business._run(db, scope, run_id)
        values = {}
        for table in (*_TABLES, "formal_runs", "formal_run_input_manifests", "formal_source_bindings",
                "xingshi_formal_executions", "formal_run_source_activations", "formal_run_input_consumptions",
                "formal_run_input_manifest_members", "run_receipts"):
            if table not in tables:
                values[table] = None
                continue
            column = "formal_run_id" if table == "xingshi_formal_executions" else "run_id"
            workspace = "" if table in {"formal_run_input_manifest_members", "run_receipts"} else "workspace_id=? AND "
            parameters = (run_id,) if not workspace else (scope.workspace_id, run_id)
            values[table] = [dict(row) for row in db.execute(
                f"SELECT * FROM {table} WHERE {workspace}{column}=? ORDER BY rowid", parameters)]
        values["queue"] = [dict(row) for row in db.execute(
            "SELECT * FROM xingshi_job_queue WHERE workspace_id=? AND job_id=?", (scope.workspace_id, run["job_id"]))]
        rows.append(values)
    verified = []
    for key in context["verified"]:
        if key[0] == "bundle":
            value = {"kind": key[0], "bundle_json": key[1], "bundle_sha256": key[2],
                "scope": asdict(key[3]), "run_revision": key[4]}
        elif key[0] == "source":
            value = {"kind": key[0], "source_row": key[1], "scope": asdict(key[2]),
                "run_revision": key[3], "bundle_sha256": key[4]}
        else:
            raise MobileFormalPolicyError("xingshi.formal.managed_policy_read_scope_invalid")
        verified.append((readonly_value_digest(value), value))
    authority = context["authorities"].get(scope)
    inputs = [] if authority is None else [authority.inputs[key] for key in sorted(authority.inputs)]
    return readonly_value_digest({"scope": asdict(scope), "rows": rows,
        "verified": [value for _, value in sorted(verified, key=lambda item: item[0])], "inputs": inputs})


def readonly_value_digest(value):
    """Ephemeral read guard only; never a source/receipt hash algorithm."""
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    for part in encoder.iterencode(value):
        digest.update(part.encode("utf-8"))
    return digest.hexdigest()
