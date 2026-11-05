"""Android-owned indexes for original Rust governance records, not a state machine."""

DDL = (
    """CREATE TABLE governance_proposals (
        proposal_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
        binding_json TEXT NOT NULL CHECK(json_valid(binding_json) AND json_type(binding_json)='object'),
        proposal_kind TEXT NOT NULL CHECK(proposal_kind IN ('add_external_core_admin','remove_external_core_admin','persona_update','work_mode_update','canvas_replace','beichen_core_switch')),
        governance_revision INTEGER NOT NULL CHECK(governance_revision>0),
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        deadline_at_unix_ms INTEGER NOT NULL CHECK(deadline_at_unix_ms=created_at_unix_ms+604800000),
        state TEXT NOT NULL CHECK(state IN ('pending','approved','rejected','expired','invalidated','applying','applied','apply_failed')),
        FOREIGN KEY(workspace_id) REFERENCES formal_memory_source_bindings(workspace_id) ON DELETE RESTRICT)""",
    """CREATE INDEX governance_proposals_state_deadline ON governance_proposals(state,deadline_at_unix_ms,proposal_id)""",
    """CREATE TRIGGER governance_proposal_binding_immutable BEFORE UPDATE ON governance_proposals
        WHEN OLD.proposal_id IS NOT NEW.proposal_id OR OLD.workspace_id IS NOT NEW.workspace_id
        OR OLD.binding_json IS NOT NEW.binding_json OR OLD.proposal_kind IS NOT NEW.proposal_kind
        OR OLD.governance_revision IS NOT NEW.governance_revision
        OR OLD.created_at_unix_ms IS NOT NEW.created_at_unix_ms OR OLD.deadline_at_unix_ms IS NOT NEW.deadline_at_unix_ms
        BEGIN SELECT RAISE(ABORT,'governance proposal binding is immutable'); END""",
    """CREATE TABLE governance_proposal_voters (
        proposal_id TEXT NOT NULL REFERENCES governance_proposals(proposal_id) ON DELETE RESTRICT,
        principal_kind TEXT NOT NULL CHECK(principal_kind IN ('person','software')), principal_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL CHECK(ordinal>=0),
        CHECK((principal_kind='person' AND substr(principal_id,1,4)='PID_') OR (principal_kind='software' AND principal_id='beichen')),
        PRIMARY KEY(proposal_id,principal_kind,principal_id),
        UNIQUE(proposal_id,ordinal))""",
    """CREATE TRIGGER governance_voters_immutable_update BEFORE UPDATE ON governance_proposal_voters
        BEGIN SELECT RAISE(ABORT,'governance voters are frozen'); END""",
    """CREATE TRIGGER governance_voters_immutable_delete BEFORE DELETE ON governance_proposal_voters
        BEGIN SELECT RAISE(ABORT,'governance voters are frozen'); END""",
    """CREATE TABLE consumed_reauth_receipts (
        receipt_id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL REFERENCES governance_proposals(proposal_id) ON DELETE RESTRICT,
        person_id TEXT NOT NULL CHECK(substr(person_id,1,4)='PID_'), candidate_sha256 TEXT NOT NULL CHECK(length(candidate_sha256)=64 AND candidate_sha256 NOT GLOB '*[^0-9a-f]*'),
        decision TEXT NOT NULL CHECK(decision IN ('yes','no')), credential_revision INTEGER NOT NULL CHECK(credential_revision>0),
        governance_revision INTEGER NOT NULL CHECK(governance_revision>0), consumed_at_unix_ms INTEGER NOT NULL CHECK(consumed_at_unix_ms>0))""",
    """CREATE TABLE governance_votes (
        proposal_id TEXT NOT NULL REFERENCES governance_proposals(proposal_id) ON DELETE RESTRICT,
        principal_kind TEXT NOT NULL CHECK(principal_kind IN ('person','software')), principal_id TEXT NOT NULL,
        decision TEXT NOT NULL CHECK(decision IN ('yes','no')), reauth_receipt_id TEXT,
        cast_at_unix_ms INTEGER NOT NULL CHECK(cast_at_unix_ms>0), PRIMARY KEY(proposal_id,principal_kind,principal_id),
        CHECK((principal_kind='person' AND reauth_receipt_id IS NOT NULL) OR (principal_kind='software' AND principal_id='beichen' AND reauth_receipt_id IS NULL)),
        FOREIGN KEY(proposal_id,principal_kind,principal_id) REFERENCES governance_proposal_voters(proposal_id,principal_kind,principal_id) ON DELETE RESTRICT,
        FOREIGN KEY(reauth_receipt_id) REFERENCES consumed_reauth_receipts(receipt_id) ON DELETE RESTRICT)""",
    """CREATE UNIQUE INDEX governance_votes_reauth_once ON governance_votes(reauth_receipt_id) WHERE reauth_receipt_id IS NOT NULL""",
    """CREATE TABLE governance_apply_receipts (
        proposal_id TEXT PRIMARY KEY REFERENCES governance_proposals(proposal_id) ON DELETE RESTRICT,
        receipt_id TEXT NOT NULL UNIQUE, record_json TEXT NOT NULL CHECK(json_valid(record_json) AND json_type(record_json)='object'),
        recorded_at_unix_ms INTEGER NOT NULL CHECK(recorded_at_unix_ms>0))""",
    """CREATE TRIGGER governance_consumed_receipt_immutable_update BEFORE UPDATE ON consumed_reauth_receipts
        BEGIN SELECT RAISE(ABORT,'reauth receipt consumption is immutable'); END""",
    """CREATE TRIGGER governance_consumed_receipt_immutable_delete BEFORE DELETE ON consumed_reauth_receipts
        BEGIN SELECT RAISE(ABORT,'reauth receipt consumption is immutable'); END""",
    """CREATE TRIGGER governance_vote_immutable_update BEFORE UPDATE ON governance_votes
        BEGIN SELECT RAISE(ABORT,'governance votes are immutable'); END""",
    """CREATE TRIGGER governance_vote_immutable_delete BEFORE DELETE ON governance_votes
        BEGIN SELECT RAISE(ABORT,'governance votes are immutable'); END""",
    """CREATE TRIGGER governance_apply_receipt_immutable_update BEFORE UPDATE ON governance_apply_receipts
        BEGIN SELECT RAISE(ABORT,'governance apply receipt is immutable'); END""",
    """CREATE TRIGGER governance_apply_receipt_immutable_delete BEFORE DELETE ON governance_apply_receipts
        BEGIN SELECT RAISE(ABORT,'governance apply receipt is immutable'); END""",
)
