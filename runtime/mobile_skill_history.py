"""Accept both recorded tool spellings in the unchanged owner proof readers."""
import json
from types import SimpleNamespace

from mobile_skill_contract import AUTHORING_PREFIX, INVOKE_ID


def _identity(operation):
    return ((f"beichen.sequence.authoring.{operation}", f"sequence_authoring_{operation}"),
            (AUTHORING_PREFIX + operation, "beichen_skill_authoring_" + operation))


class _ToolReadback:
    """Project only a matched tool identity in decoded, local proof material."""
    def __init__(self, repository, source, target, *, require_match=False):
        self.repository, self.source, self.target = repository, source, target
        self.require_match = require_match

    def __getattr__(self, name):
        return getattr(self.repository, name)

    def _project(self, value):
        if (value.capability_id, value.llm_name) == self.source:
            return value.model_copy(update={"capability_id": self.target[0], "llm_name": self.target[1]})
        if self.require_match:
            raise ValueError("Recorded tool identity does not match the alternate proof spelling")
        return value

    def _decode_request(self, row):
        return self._project(self.repository._decode_request(row))

    def _decode_result(self, row):
        return self._project(self.repository._decode_result(row))


def _localized_grant(proof, source_id, target_id):
    grant = proof.get("confirmation_grant")
    if not isinstance(grant, dict) or grant.get("capability_id") != source_id:
        return None
    return {**proof, "confirmation_grant": {**grant, "capability_id": target_id}}


def install_skill_managed_history():
    import mobile_sequence_managed_nodes as owner

    original = owner._approved
    if getattr(original, "android_skill_history", False):
        return

    def approved(entry, row, host=None):
        if original(entry, row, host):
            return True
        if row is None or host is None or host.app is None:
            return False
        proof = row["approval"]
        authority = proof.get("authority")
        if type(entry) is owner.ManagedSkillEntry and authority in {"authenticated_beichen_run", "authenticated_human_core"}:
            target, source = _identity("put_skill")
        elif type(entry) is owner.ManagedMCPEntry and authority == "authenticated_human_core_mcp":
            source, target = _identity("put_mcp")
        else:
            return False
        if authority != "authenticated_beichen_run":
            proof = _localized_grant(proof, source[0], target[0])
            if proof is None:
                return False
        state = host.app.runtime_state
        readback = _ToolReadback(state.tool_executions, source, target, require_match=True)
        view = SimpleNamespace(scope=host.scope, app=SimpleNamespace(runtime_state=SimpleNamespace(
            tool_executions=readback, run_repository=state.run_repository)))
        return original(entry, {**row, "approval": proof}, view)

    approved.android_skill_history = True
    owner._approved = approved


def bind_skill_publication_history(activation):
    original = activation._restored_material
    older, current = _identity("publish_candidate")

    def restored_material(row):
        approval = json.loads(row["approval_json"])
        if approval.get("authority") == "authenticated_human_core":
            local = _localized_grant(approval, current[0], older[0])
            if local is not None:
                row = {**dict(row), "approval_json": json.dumps(local)}
        return original(row)

    activation._restored_material = restored_material


def bind_skill_managed_receipt_history(managed):
    if managed is None:
        return
    original = type(managed)._receipt_sequence_proof

    def proof(identity, receipt, now):
        app = managed.host.app
        if app is None:
            return original(managed, identity, receipt, now)
        state = app.runtime_state
        reader = _ToolReadback(state.tool_executions, (INVOKE_ID, "beichen_skill_invoke"),
            ("beichen.sequence.run_protocol", "beichen_sequence_run_protocol"))
        state_view = SimpleNamespace(_database=state._database, run_repository=state.run_repository,
            response_outbox=state.response_outbox, tool_executions=reader)
        app_view = SimpleNamespace(runtime_state=state_view, sequence_runtime=app.sequence_runtime)
        owner_view = SimpleNamespace(host=SimpleNamespace(app=app_view), scope=managed.scope, mcp_hosts=managed.mcp_hosts)
        return original(owner_view, identity, receipt, now)

    managed._receipt_sequence_proof = proof
