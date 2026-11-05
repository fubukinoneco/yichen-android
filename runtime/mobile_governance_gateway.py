"""Original governance tools on the authenticated Android production owner.

The original vote handler applies content synchronously. Android's real fence
drains the voting Run too, so only its first known authorized adoption is
deferred to the existing UI poll after that Run has finished. Unknown effects
remain durable and require explicit proposal recovery; no retry thread exists.
"""

from __future__ import annotations

from dataclasses import replace
import threading

from core.beichen_hub.governance.capabilities import (
    GovernanceCapabilityProvider, PROPOSAL_DESIGN_OPERATION,
    PROPOSAL_VIEW_OPERATION, PROPOSAL_VOTE_OPERATION,
)
from core.beichen_hub.governance.content_apply import GovernanceApplyCommand
from core.beichen_hub.sidecar_protocol import SidecarHostGatewayError
from mobile_persona_commands import (
    _binding, _keys, _payload, _proposal_id, reconcile_applied_reflection,
    verify_applied_readback,
)


OPERATIONS = frozenset({PROPOSAL_DESIGN_OPERATION, PROPOSAL_VIEW_OPERATION, PROPOSAL_VOTE_OPERATION})


class MobileGovernanceProvider:
    """Reuse the original definitions/handlers, with the Android owner fence."""

    provider_id = GovernanceCapabilityProvider.provider_id

    def __init__(self, gateway):
        self.gateway = gateway

    def load(self):
        owned = GovernanceCapabilityProvider(self.gateway,
            content_apply_owner_provider=self.gateway.content_owner).load()
        plain = GovernanceCapabilityProvider(self.gateway).load()
        vote = next(item for item in plain if item.definition.capability_id == PROPOSAL_VOTE_OPERATION)
        output = []
        for item in owned:
            if item.definition.capability_id == PROPOSAL_VOTE_OPERATION:
                output.append(vote)
                continue
            schema = _payload(item.definition.input_schema)
            if item.definition.capability_id == PROPOSAL_DESIGN_OPERATION:
                schema["properties"]["kind"]["enum"] = ["persona_update", "work_mode_update"]
                schema["properties"].pop("target_person_id")
            elif item.definition.capability_id == PROPOSAL_VIEW_OPERATION:
                schema["properties"]["limit"]["maximum"] = 100
            output.append(replace(item, definition=item.definition.model_copy(update={"input_schema": schema})))
        return tuple(output)


class MobileGovernanceGateway:
    def __init__(self, owner):
        self.owner = owner
        self._pending = {}
        self._lock = threading.Lock()
        self._pump_lock = threading.Lock()

    def content_owner(self):
        return _binding(self.owner)[2]

    def _trusted(self, run_id):
        host, repository, content = _binding(self.owner)
        with host.identity.authenticated_operation(repository._scope):
            record = host.trusted_run(run_id)
            if record.state.status.value != "running":
                raise SidecarHostGatewayError("mobile.governance.run_inactive")
            if record.root_event.source.metadata.get("context_policy") == "formal_input_only":
                kernel = host._formal_kernel
                if kernel is None:
                    raise SidecarHostGatewayError("xingshi.formal.execution_not_bound")
                binding = kernel.trusted_execution(run_id, record)
                kernel.business.assert_model_step(host.scope, binding["formal_run_id"],
                    binding["step_id"], binding["source_manifest_sha256"], attempt=binding["attempt"])
        return host, repository, content, record

    def request(self, run_id, operation, payload):
        if operation not in OPERATIONS:
            raise SidecarHostGatewayError("mobile.governance.operation_unsupported")
        payload = _payload(payload)
        host, repository, content, record = self._trusted(run_id)
        if operation == PROPOSAL_DESIGN_OPERATION:
            _keys(payload, ("kind", "reason", "candidate_ref", "candidate_sha256",
                "candidate_byte_length", "base_revision"))
            if payload["kind"] not in {"persona_update", "work_mode_update"}:
                raise SidecarHostGatewayError("beichen.governance.proposal_kind_invalid")
            content.read_frozen_candidate(**{key: payload[key] for key in (
                "candidate_ref", "candidate_sha256", "candidate_byte_length")})
            output = repository.call({"op": "create_beichen", **payload})
        elif operation == PROPOSAL_VIEW_OPERATION:
            _keys(payload, (), ("proposal_id", "limit"))
            if "proposal_id" in payload:
                output = {"proposal": repository.call({"op": "get",
                    "proposal_id": _proposal_id(payload["proposal_id"])})}
            else:
                limit = payload.get("limit", 32)
                if type(limit) is not int or not 1 <= limit <= 100:
                    raise SidecarHostGatewayError("mobile.governance.request_invalid")
                output = {"proposals": repository.call({"op": "page", "limit": limit, "offset": 0})["records"]}
        else:
            _keys(payload, ("proposal_id", "decision"))
            if payload["decision"] not in {"yes", "no"}:
                raise SidecarHostGatewayError("mobile.governance.request_invalid")
            output = repository.call({"op": "cast_beichen_vote",
                "proposal_id": _proposal_id(payload["proposal_id"]), "decision": payload["decision"]})
            command = output["apply_command"]
            if command is not None:
                parsed = GovernanceApplyCommand.model_validate(command)
                with self._lock:
                    self._pending[parsed.proposal_id] = {
                        "run_id": run_id, "repository": repository, "content": content,
                        "generation": content._mobile_barrier.generation,
                    }
        current = self._trusted(run_id)[3]
        if current.root_event != record.root_event:
            raise SidecarHostGatewayError("mobile.formal_host.run_scope_mismatch")
        return output

    def pump(self):
        """At most one first adoption per poll; no effect retries after failure."""
        if not self._pump_lock.acquire(blocking=False):
            return {"state": "busy", "pending": len(self._pending), "applied": []}
        try:
            with self._lock:
                if not self._pending:
                    return {"state": "idle", "pending": 0, "applied": []}
            host, repository, content = _binding(self.owner)
            if content._mobile_barrier.coordinator.active_count:
                return {"state": "waiting_for_runs", "pending": len(self._pending), "applied": []}
            with self._lock:
                proposal_id, pending = next(iter(self._pending.items()))
                # Consume the first-attempt ticket without holding this lock
                # across drain: a newly active Run may itself cast a vote.
                del self._pending[proposal_id]
            if (pending["repository"] is not repository or pending["content"] is not content
                    or pending["generation"] != content._mobile_barrier.generation):
                return {"state": "recovery_required", "proposal_id": proposal_id,
                    "pending": len(self._pending), "applied": []}
            try:
                proposal = repository.call({"op": "get", "proposal_id": proposal_id})
                if proposal["state"] in {"approved", "applying"}:
                    proposal = repository.apply(proposal_id)
                verify_applied_readback(content, proposal)
                reconcile_applied_reflection(self.owner, proposal)
                return {"state": proposal["state"], "proposal_id": proposal_id,
                    "pending": len(self._pending),
                    "applied": [proposal_id] if proposal["state"] == "applied" else []}
            except Exception as error:
                return {"state": "recovery_required", "proposal_id": proposal_id,
                    "error_code": getattr(error, "code", "mobile.governance.adoption_unknown"),
                    "pending": len(self._pending), "applied": []}
        finally:
            self._pump_lock.release()
