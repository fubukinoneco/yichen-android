"""The current PC Module01 debug field on the original Android settings store."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from core.beichen_hub.agent import AgentConfig, AgentConfigStore
from core.beichen_hub.application import (
    Module01RuntimeRevisionConflict,
    Module01RuntimeSettings,
    RuntimeHubSettingsStore,
)
from core.beichen_hub.responsibility import ResponsibilityConfig, ResponsibilityConfigStore

DEFAULT_ANDROID_CONTEXT_TOKENS = 128_000


class ConversationDebugSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    cot_enabled: StrictBool = False


class MobileModule01RuntimeSettings(Module01RuntimeSettings):
    conversation_debug: ConversationDebugSettings = Field(default_factory=ConversationDebugSettings)


class MobileRuntimeHubSettingsStore(RuntimeHubSettingsStore):
    def _module01_runtime_from_payload(self, payload, *, agent_base, responsibility_base):
        original = super()._module01_runtime_from_payload(payload,
            agent_base=agent_base, responsibility_base=responsibility_base)
        section = payload.get("module01_runtime") or {}
        return MobileModule01RuntimeSettings.model_validate({
            **original.model_dump(mode="json"),
            "conversation_debug": section.get("conversation_debug", {}),
        })

    def update_module01_runtime(self, *, expected_revision, agent_updates,
                               responsibility_updates, conversation_debug_updates=None,
                               agent_base=None, responsibility_base=None):
        if type(expected_revision) is not int:
            raise ValueError("expected_revision must be an integer")
        if set(agent_updates) - self.MODULE01_AGENT_FIELDS:
            raise ValueError("unsupported module01 AgentConfig fields")
        if set(responsibility_updates) - self.MODULE01_RESPONSIBILITY_FIELDS:
            raise ValueError("unsupported module01 ResponsibilityConfig fields")
        debug_updates = {} if conversation_debug_updates is None else conversation_debug_updates
        if set(debug_updates) - {"cot_enabled"}:
            raise ValueError("unsupported module01 ConversationDebugSettings fields")
        # One original lock/CAS/atomic write, never a second debug-only settings file.
        with self._lock:
            payload = self._read()
            current = self._module01_runtime_from_payload(payload,
                agent_base=agent_base or AgentConfigStore().load(),
                responsibility_base=responsibility_base or ResponsibilityConfigStore().load())
            if current.revision != expected_revision:
                raise Module01RuntimeRevisionConflict("module01 runtime settings revision conflict")
            updated = MobileModule01RuntimeSettings(
                revision=current.revision + 1,
                agent=AgentConfig.model_validate({**current.agent.model_dump(mode="json"),
                    **dict(agent_updates), "max_model_invocations": -1, "max_tool_calls": -1}),
                responsibility=ResponsibilityConfig.model_validate({
                    **current.responsibility.model_dump(mode="json"), **dict(responsibility_updates)}),
                conversation_debug=ConversationDebugSettings.model_validate({
                    **current.conversation_debug.model_dump(mode="json"), **dict(debug_updates)}),
            )
            payload["module01_runtime"] = updated.model_dump(mode="json")
            self._write(payload)
            return updated


def install_mobile_runtime_settings(application):
    with application._module01_runtime_lock:
        original = application.hub_settings
        store = MobileRuntimeHubSettingsStore(original.path)
        store.bind_appearance_persona_store(application.persona_store)
        value = store.load_module01_runtime(agent_base=application._module01_agent_base,
            responsibility_base=application._module01_responsibility_base)
        # One upgrade, not an override on every login or every model invocation.
        with store._lock:
            payload = store._read()
            if payload.get("android_context_128k_revision") != 1:
                value = store.update_module01_runtime(expected_revision=value.revision,
                    agent_updates={"max_context_tokens": DEFAULT_ANDROID_CONTEXT_TOKENS,
                        "reserved_output_tokens": min(value.agent.reserved_output_tokens, DEFAULT_ANDROID_CONTEXT_TOKENS - 256)}, responsibility_updates={},
                    agent_base=application._module01_agent_base,
                    responsibility_base=application._module01_responsibility_base)
                payload = store._read()
                payload["android_context_128k_revision"] = 1
                store._write(payload)
        application.hub_settings = store
        application._module01_runtime = value
        application.agent_runner.config = value.agent


def update_mobile_runtime_policy(application, *, expected_revision, agent_updates,
                                 responsibility_updates, conversation_debug_updates):
    with application._module01_runtime_lock:
        previous = application._module01_runtime
        updated = application.hub_settings.update_module01_runtime(
            expected_revision=expected_revision, agent_updates=agent_updates,
            responsibility_updates=responsibility_updates,
            conversation_debug_updates=conversation_debug_updates,
            agent_base=application._module01_agent_base,
            responsibility_base=application._module01_responsibility_base)
        if updated.agent != previous.agent:
            application.agent_runner.config = updated.agent
        if updated.responsibility != previous.responsibility:
            application.runtime_state.replace_responsibility_config(updated.responsibility)
        application._module01_runtime = updated
        return updated
