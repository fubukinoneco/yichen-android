"""Reserved relationship handling for private Android restore candidates."""
from __future__ import annotations

import copy

from xingshi_contracts import checked_int
from xingshi_self_identity import (
    BEICHEN_SELF_PERSON_ID, SelfIdentityConflict, _initial_record, _insert_self, _validate_row, read_self_identity,
)


def validate_archived_self_identities(connection):
    """Archive framing contains authoritative rows, not derived bindings."""
    if connection.execute(
        "SELECT 1 FROM relationship_person_identity_registry AS person "
        "WHERE person_id=? AND NOT EXISTS (SELECT 1 FROM formal_memory_source_bindings AS scope "
        "WHERE scope.workspace_id=person.workspace_id) LIMIT 1", (BEICHEN_SELF_PERSON_ID,)).fetchone():
        raise SelfIdentityConflict()
    for row in connection.execute("SELECT workspace_id FROM formal_memory_source_bindings"):
        read_self_identity(connection, row["workspace_id"], require_bindings=False)


def _binding(connection, workspace):
    return connection.execute("SELECT person_id,source_scope_id FROM formal_memory_source_bindings "
        "WHERE workspace_id=?", (workspace,)).fetchone()


def capture_target_self(connection, scope):
    binding = _binding(connection, scope.workspace_id)
    if binding is None or tuple(binding) != (scope.person_id, scope.source_scope_id):
        raise SelfIdentityConflict()
    return read_self_identity(connection, scope.workspace_id)


def _assert_available_accounts(connection, workspace, value):
    for key in value["channel_identity_index"]:
        if connection.execute("SELECT 1 FROM relationship_account_bindings "
                "WHERE workspace_id=? AND account_key=?", (workspace, key)).fetchone():
            raise SelfIdentityConflict()


def stage_restored_self(connection, *, previous_scope, previous, write_workspace, name, now):
    """After exact source-copy validation, before signing the private DB pair.

    A signed historical workspace keeps its own issuance and provenance. A
    fresh write namespace receives a new issuance with only its own local
    communication preferences, never another device's resolved identity.
    """
    old_workspace = previous_scope.workspace_id
    expected = (previous_scope.person_id, previous_scope.source_scope_id)
    current_binding = _binding(connection, write_workspace)
    if (not connection.in_transaction or old_workspace == write_workspace
            or current_binding is None or tuple(current_binding) != expected):
        raise SelfIdentityConflict()
    checked_int(now, minimum=1)
    if previous is not None:
        _validate_row(old_workspace, previous.record)
        checked_int(previous.issued_at, minimum=1)
    old_binding = _binding(connection, old_workspace)
    imported = read_self_identity(connection, old_workspace)
    if old_binding is not None and tuple(old_binding) != expected and (previous is not None or imported is not None):
        raise SelfIdentityConflict()
    preferences = previous
    if old_binding is not None and imported is not None:
        preferences = imported
        if previous is not None and previous.issued_at != imported.issued_at:
            if connection.execute("UPDATE relationship_person_identity_registry SET created_at_unix_ms=? "
                    "WHERE workspace_id=? AND person_id=? AND created_at_unix_ms=?",
                    (previous.issued_at, old_workspace, BEICHEN_SELF_PERSON_ID, imported.issued_at)).rowcount != 1:
                raise SelfIdentityConflict()
    elif old_binding is not None and previous is not None:
        _assert_available_accounts(connection, old_workspace, previous.record)
        _insert_self(connection, old_workspace, previous.record, previous.issued_at, now)
    if preferences is None:
        # Both sides lack a local self. The live settings owner will initialize
        # on next readiness; restoration never guesses its name.
        return
    if read_self_identity(connection, write_workspace) is not None:
        raise SelfIdentityConflict()
    value = _initial_record(write_workspace, name, now)
    for field in ("channel_identity_index", "channel_identities"):
        value[field] = copy.deepcopy(preferences.record[field])
    _assert_available_accounts(connection, write_workspace, value)
    _insert_self(connection, write_workspace, value, now, now)
