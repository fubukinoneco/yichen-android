"""Plan management authority, separate from permissions for eventual effects."""
from core.beichen_hub.authz import BeichenAuthorizationCapabilityPolicy
from core.beichen_hub.contracts import EventType
from core.beichen_hub.governance.contracts import HardPermission


MUTATIONS = frozenset({"beichen.schedule.create", "beichen.schedule.update",
                       "beichen.schedule.cancel", "beichen.schedule.delete"})


class MobileScheduleAuthorizationPolicy:
    def __init__(self, host, router, delegate):
        self.host, self.router, self.delegate = host, router, delegate

    def evaluate(self, request, definition, context):
        if definition.capability_id not in MUTATIONS:
            return self.delegate.evaluate(request, definition, context)
        # Keep the original policy's recovery and hard-effect evaluation. The
        # per-call closure cannot leak one run's authority into another worker.
        policy = BeichenAuthorizationCapabilityPolicy(
            delegate=self.delegate._delegate,
            effect_authorizer=self.delegate._effect_authorizer,
            recovery_state_provider=self.delegate._recovery_state_provider,
            beichen_effect_authorizer=lambda permission: self._authorize(context, permission))
        return policy.evaluate(request, definition, context)

    def _authorize(self, context, permission):
        if permission != HardPermission.AUTOMATION_MANAGE:
            return False
        self.host.governance.authorize(self.host.scope, action="automation.manage")
        record = self.host.app.runtime_state.run_repository.get(str(context.run_id))
        if record is None or context.root_event != record.root_event:
            raise ValueError("mobile.schedule.run_scope_mismatch")
        event = record.root_event
        if event.source.adapter == "beichen_internal":
            if event.event_type != EventType.SCHEDULED_TASK_TRIGGER and not self.router.is_schedule_review(record):
                raise ValueError("mobile.schedule.internal_origin_unverified")
            # Verifies the durable occurrence, original factory event, indexed
            # run, creator and current installation scope, not model flags.
            self.router._scheduled_target(record)
            return True
        self.host.trusted_run(str(context.run_id), read_only=True)
        binding = context.governance_caller_binding
        if binding is None or str(binding.run_id) != str(context.run_id):
            raise ValueError("mobile.schedule.caller_unverified")
        return self.host.effect_authorizer.authorize_tool(binding, permission)
