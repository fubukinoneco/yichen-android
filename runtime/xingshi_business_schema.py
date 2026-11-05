"""SQLite indexes for lossless original entity/receipt JSON, not a second model.

The original PostgreSQL JSON DTO is authoritative. Indexed columns below are
checked against that DTO on every read; changes and provenance remain in the
same transaction as its revision and the formal receipt.
"""
from xingshi_business_contracts import DATASETS

DDL = (
    """CREATE TABLE formal_runs (
        run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id),
        job_id TEXT NOT NULL UNIQUE, task_kind TEXT NOT NULL, period_key TEXT NOT NULL,
        generation INTEGER NOT NULL CHECK(generation>0), status TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision>0), record_json TEXT NOT NULL CHECK(json_valid(record_json)),
        UNIQUE(workspace_id,task_kind,period_key,generation))""",
    """CREATE TABLE formal_period_heads (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id),
        task_kind TEXT NOT NULL, period_key TEXT NOT NULL, head_run_id TEXT NOT NULL REFERENCES formal_runs(run_id),
        head_generation INTEGER NOT NULL CHECK(head_generation>0), revision INTEGER NOT NULL CHECK(revision>0),
        updated_at_unix_ms INTEGER NOT NULL CHECK(updated_at_unix_ms>0), PRIMARY KEY(workspace_id,task_kind,period_key))""",
    """CREATE TABLE formal_steps (
        run_id TEXT NOT NULL REFERENCES formal_runs(run_id), step_id TEXT NOT NULL, step_kind TEXT NOT NULL,
        status TEXT NOT NULL, attempt INTEGER NOT NULL CHECK(attempt>0),
        record_json TEXT NOT NULL CHECK(json_valid(record_json)), PRIMARY KEY(run_id,step_id),
        UNIQUE(run_id,step_kind))""",
    """CREATE TABLE formal_barriers (
        run_id TEXT NOT NULL REFERENCES formal_runs(run_id), barrier_id TEXT NOT NULL, barrier_kind TEXT NOT NULL,
        status TEXT NOT NULL, record_json TEXT NOT NULL CHECK(json_valid(record_json)), PRIMARY KEY(run_id,barrier_id),
        UNIQUE(run_id,barrier_kind))""",
    """CREATE TABLE formal_source_bindings (
        workspace_id TEXT NOT NULL, binding_id TEXT NOT NULL, run_id TEXT NOT NULL UNIQUE REFERENCES formal_runs(run_id),
        source_kind TEXT NOT NULL, source_ref TEXT NOT NULL, source_sha256 TEXT NOT NULL,
        receipt_json TEXT NOT NULL CHECK(json_valid(receipt_json)), created_at_unix_ms INTEGER NOT NULL,
        PRIMARY KEY(workspace_id,binding_id))""",
    """CREATE TABLE formal_run_input_manifests (
        run_id TEXT PRIMARY KEY REFERENCES formal_runs(run_id), workspace_id TEXT NOT NULL,
        task_kind TEXT NOT NULL, period_key TEXT NOT NULL, bundle_json TEXT NOT NULL CHECK(json_valid(bundle_json)),
        bundle_sha256 TEXT NOT NULL, created_at_unix_ms INTEGER NOT NULL)""",
    """CREATE TABLE formal_run_input_manifest_members (
        run_id TEXT NOT NULL REFERENCES formal_runs(run_id), organizer_input_seq INTEGER NOT NULL CHECK(organizer_input_seq>0),
        canonical_memory_id TEXT NOT NULL, memory_revision INTEGER NOT NULL, origin_kind TEXT NOT NULL,
        member_json TEXT NOT NULL CHECK(json_valid(member_json)), PRIMARY KEY(run_id,organizer_input_seq))""",
    """CREATE TABLE formal_run_input_consumptions (
        workspace_id TEXT NOT NULL, period_kind TEXT NOT NULL, organizer_input_seq INTEGER NOT NULL,
        run_id TEXT NOT NULL REFERENCES formal_runs(run_id), disposition TEXT NOT NULL CHECK(disposition='consumed'),
        consumed_at_unix_ms INTEGER NOT NULL, PRIMARY KEY(workspace_id,period_kind,organizer_input_seq))""",
    """CREATE TABLE formal_run_source_activations (
        run_id TEXT PRIMARY KEY REFERENCES formal_runs(run_id), workspace_id TEXT NOT NULL, task_kind TEXT NOT NULL,
        period_key TEXT NOT NULL, status TEXT NOT NULL, record_json TEXT NOT NULL CHECK(json_valid(record_json)))""",
    """CREATE TABLE formal_staged_commit_payloads (
        commit_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES formal_runs(run_id), workspace_id TEXT NOT NULL,
        proposal_envelopes_json TEXT NOT NULL CHECK(json_valid(proposal_envelopes_json)), payload_sha256 TEXT NOT NULL,
        expected_cognition_epoch INTEGER, staged_at_unix_ms INTEGER NOT NULL)""",
    """CREATE TABLE commit_receipts (
        commit_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES formal_runs(run_id), step_id TEXT NOT NULL,
        record_json TEXT NOT NULL CHECK(json_valid(record_json)), UNIQUE(run_id,step_id))""",
    """CREATE TABLE run_receipts (
        receipt_id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE REFERENCES formal_runs(run_id),
        status TEXT NOT NULL, record_json TEXT NOT NULL CHECK(json_valid(record_json)))""",
    """CREATE TABLE cognition_workspace_epochs (
        workspace_id TEXT PRIMARY KEY REFERENCES formal_memory_source_bindings(workspace_id),
        current_set_epoch INTEGER NOT NULL CHECK(current_set_epoch>=0), updated_at_unix_ms INTEGER NOT NULL)""",
    """CREATE TABLE cognition_fast_map (
        workspace_id TEXT NOT NULL, cognition_id TEXT NOT NULL, cognition_revision INTEGER NOT NULL,
        record_json TEXT NOT NULL CHECK(json_valid(record_json)), PRIMARY KEY(workspace_id,cognition_id))""",
    """CREATE TABLE relationship_person_identity_registry (
        workspace_id TEXT NOT NULL, person_id TEXT NOT NULL, identity_kind TEXT NOT NULL CHECK(identity_kind='current'),
        lifecycle_status TEXT NOT NULL CHECK(lifecycle_status IN ('active','tombstoned')),
        created_at_unix_ms INTEGER NOT NULL, tombstoned_at_unix_ms INTEGER, PRIMARY KEY(workspace_id,person_id))""",
    """CREATE TABLE relationship_account_bindings (
        workspace_id TEXT NOT NULL, account_key TEXT NOT NULL, account_value TEXT NOT NULL,
        record_id TEXT NOT NULL, person_id TEXT NOT NULL, created_at_unix_ms INTEGER NOT NULL, updated_at_unix_ms INTEGER NOT NULL,
        PRIMARY KEY(workspace_id,account_key))""",
    """CREATE TABLE relationship_person_edges (
        workspace_id TEXT NOT NULL, source_record_id TEXT NOT NULL, target_record_id TEXT NOT NULL,
        record_json TEXT NOT NULL CHECK(json_valid(record_json)), PRIMARY KEY(workspace_id,source_record_id,target_record_id))""",
    """CREATE TABLE social_organization_memberships (
        workspace_id TEXT NOT NULL, organization_id TEXT NOT NULL, person_record_id TEXT NOT NULL,
        record_json TEXT NOT NULL CHECK(json_valid(record_json)), PRIMARY KEY(workspace_id,organization_id,person_record_id))""",
    """CREATE TABLE backup_change_ledger (
        change_seq INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT NOT NULL, table_name TEXT NOT NULL,
        operation TEXT NOT NULL CHECK(operation IN ('insert','update','delete')), row_key TEXT NOT NULL,
        row_json TEXT NOT NULL CHECK(json_valid(row_json)), changed_at_unix_ms INTEGER NOT NULL)""",
    """CREATE TABLE xingshi_formal_executions (
        beichen_run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, formal_run_id TEXT NOT NULL REFERENCES formal_runs(run_id),
        job_id TEXT NOT NULL, step_id TEXT NOT NULL, attempt INTEGER NOT NULL CHECK(attempt>0),
        binding_json TEXT NOT NULL CHECK(json_valid(binding_json)), UNIQUE(formal_run_id,step_id,attempt))""",
    """CREATE TABLE xingshi_formal_candidates (
        workspace_id TEXT NOT NULL, formal_run_id TEXT NOT NULL REFERENCES formal_runs(run_id),
        formal_step_id TEXT NOT NULL, candidate_digest_sha256 TEXT NOT NULL,
        result_json TEXT NOT NULL CHECK(json_valid(result_json)), PRIMARY KEY(formal_run_id,formal_step_id,candidate_digest_sha256))""",
    """CREATE TABLE IF NOT EXISTS xingshi_memory_maintenance_proofs (
        workspace_id TEXT NOT NULL, canonical_memory_id TEXT NOT NULL, revision INTEGER NOT NULL,
        proof_json TEXT NOT NULL CHECK(json_valid(proof_json)), PRIMARY KEY(workspace_id,canonical_memory_id,revision))""",
) + tuple(
    f"""CREATE TABLE {table} (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id),
        {key} TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
        record_json TEXT NOT NULL CHECK(json_valid(record_json)), PRIMARY KEY(workspace_id,{key}))"""
    for table, key in DATASETS.values()
)
