"""Suppress only a verified phone image's repeated original attachment publish.

The pinned Runner repeats completed batch results after the next confirmation.
Its emission key is stable but the new trigger is different. This per-instance
adapter checks the original durable response and private image provenance; it
never changes Runtime emission validation or delivery/experience ingestion.
"""
from dataclasses import replace
from functools import wraps

from core.beichen_hub.contracts import HubResponseKind, response_id_for_emission
from core.beichen_hub.errors import HubRuntimeError, HUB_RESPONSE_DELIVERY_NOT_FOUND
from core.beichen_hub.processor import RunContext


def install_phone_attachment_replay(runner, provider):
    """Install after constructing the final app.agent_runner, before app.start."""
    from mobile_device_read_tools import MobileDeviceReadProvider
    if (not isinstance(provider, MobileDeviceReadProvider) or provider.host.app is None
            or runner is not provider.host.app.agent_runner):
        raise ValueError("mobile.phone_attachment.binding_invalid")
    original = runner._publish_tool_attachments
    if getattr(original, "android_phone_attachment_replay", False):
        if getattr(original, "android_phone_provider", None) is not provider:
            raise ValueError("mobile.phone_attachment.provider_conflict")
        return

    @wraps(original)
    def publish(context, invocation_id, results):
        if not isinstance(context, RunContext):
            return original(context, invocation_id, results)
        attachments = [result for result in results if result.response_attachments]
        if (not attachments or any(result.capability_id not in {
                "beichen.android.device.image_read", "beichen.android.device.screenshot"}
                for result in attachments)):
            return original(context, invocation_id, results)

        def publish_once(kind, items, metadata, emission_key):
            app = provider.host.app
            if (kind != HubResponseKind.PROGRESS or not isinstance(emission_key, str)
                    or not emission_key.startswith(f"tool:{invocation_id}:attachments:")
                    or app.agent_runner is not runner):
                return context._publish(kind, items, metadata, emission_key)
            try:
                existing = app.runtime.inspect_response(response_id_for_emission(
                    context.run_state.run_id, emission_key)).response
            except HubRuntimeError as error:
                if error.code != HUB_RESPONSE_DELIVERY_NOT_FOUND:
                    raise
                return context._publish(kind, items, metadata, emission_key)
            target = context.trigger_event.reply_target or context.root_event.reply_target
            if (existing is None or existing.run_id != context.run_state.run_id
                    or existing.kind != kind or existing.reply_target != target
                    or existing.items != items or existing.metadata != dict(metadata or {})):
                return context._publish(kind, items, metadata, emission_key)
            with provider.host.identity.authenticated_operation():
                proofs = [provider._validated_image_result(result) for result in attachments]
                if any(proof is None for proof in proofs):
                    return context._publish(kind, items, metadata, emission_key)
                valid_events = set()
                for proof in proofs:
                    if (proof.ticket.root_event != context.root_event
                            or proof.ticket.request.run_id != context.run_state.run_id
                            or proof.ticket.request.invocation_id != invocation_id
                            or proof.ticket.runtime_generation != context.generation
                            or proof.ticket.authorization_event is None):
                        return context._publish(kind, items, metadata, emission_key)
                    provider.assert_authority(proof.ticket.request,
                        provider.definitions[proof.ticket.request.capability_id.rsplit(".", 1)[-1]],
                        proof.context, mode=proof.ticket.mode,
                        require_confirmation=False,
                        accepted_event=proof.ticket.authorization_event)
                    valid_events.add(proof.ticket.authorization_event.event_id)
                if existing.inbound_event_id not in valid_events:
                    return context._publish(kind, items, metadata, emission_key)
                context.raise_if_cancelled()
                return existing

        return original(replace(context, _publish=publish_once), invocation_id, results)

    publish.android_phone_attachment_replay = True
    publish.android_phone_provider = provider
    runner._publish_tool_attachments = publish
