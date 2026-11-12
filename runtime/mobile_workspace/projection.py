"""Run-bound external identity projection, separate from execution ownership."""
from __future__ import annotations

from core.beichen_hub.information_control.contracts import (
    IdentityProjection, ProjectionEvidence, ProjectionStatus,
)

from .contracts import fail


class WorkspaceIdentityProjectionPort:
    def __init__(self, original, store, *, feedback=None):
        self.original, self.store, self.feedback = original, store, feedback

    def resolve_identity(self, request):
        derived = None
        if self.feedback is not None:
            record = self.feedback.runs.get(str(request.run_id))
            if self.feedback.is_workspace_feedback(record.root_event):
                derived = self.feedback.source_for_run(str(request.run_id))
        source = derived.owner_source if derived is not None else self.store.source_for_run(str(request.run_id))
        if source is None:
            return self.original.resolve_identity(request)
        if (request.path.ingress_domain.value != "external_channel"
                or request.path.stable_endpoint != "yichen_framework:" + source.workspace_id
                or request.actor.channel_account_id != source.incoming["actor"]["account_id"]):
            fail("identity_path_mismatch")
        if source.origin_route_version is not None:
            if source.has_native_person_basis:
                value = self.store.host.workspace_native_person_projection(str(request.run_id))
                value.require_internal()
                if value.source_binding_sha256 != source.binding["authority_sha256"]:
                    fail("native_person_run_mismatch")
                profile = value.person_profile
                return IdentityProjection(status=ProjectionStatus.RESOLVED,
                    revision="android.workspace.native_person:" + str(profile.revision),
                    evidence=(ProjectionEvidence(provider=("android.workspace.workbench_feedback.v1" if derived is not None
                            else "android.workspace.accepted_native_person.v1"),
                        evidence_id=derived.event_sha256 if derived is not None else value.source_binding_sha256,
                        revision=str(value.governance_revision)),),
                    canonical_subject_id=profile.person_id, permission_group_id=profile.permission_group_id,
                    person_profile=profile)
            if source.incoming["actor"]["kind"] == "user" and source.transport == "server":
                # Exact current installation relationships own Server identity.
                # Outer Host ownership or a role label never supplies a subject.
                return self.original.resolve_identity(request)
            if source.incoming["actor"]["kind"] == "bot":
                if (derived is None and source.issued is not None
                        and source.issued.event.origin.source_ref is not None):
                    # The original exact lookup may recognize the current
                    # software self only; it never supplies a human principal.
                    return self.original.resolve_identity(request)
                return IdentityProjection(status=ProjectionStatus.UNRESOLVED,
                    revision="android.workspace.external_bot.v1", evidence=(ProjectionEvidence(
                        provider="android.workspace.accepted_source.v1",
                        evidence_id=source.binding["authority_sha256"],
                        revision=str(source.authority["auth_generation"])),))
        profile = self.store.host.governance.workspace_owner_alias(source)
        evidence = (ProjectionEvidence(provider="android.workspace.accepted_source.v1",
            evidence_id=source.binding["authority_sha256"], revision=str(source.authority["auth_generation"])),)
        if profile is None:
            # A BOT or another source participant never borrows a personal-device
            # owner alias, even when it reuses the same account string.
            return IdentityProjection(status=ProjectionStatus.UNRESOLVED,
                revision="android.workspace.unresolved.v1", evidence=evidence)
        return IdentityProjection(status=ProjectionStatus.RESOLVED,
            revision="android.workspace.owner_alias:" + str(profile.revision), evidence=evidence,
            canonical_subject_id=profile.person_id, permission_group_id=profile.permission_group_id,
            person_profile=profile)
