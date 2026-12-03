"""Expose the original graph executors through the Android Skill API."""
from dataclasses import replace
from functools import wraps

from core.beichen_hub.capabilities.provider import CapabilityHandlerResult
from core.beichen_hub.contracts import AgentPendingInput, CapabilityAccessProfile, CapabilitySideEffect, ToolExecutionStatus
from core.beichen_hub.errors import HubRuntimeError
from jsonschema import Draft202012Validator
from mobile_skill_contract import (DESCRIBE_ID, FOUNDATION_SKILL_IDS, INVOCATION_IDS,
    INVOKE_ID, LIST_ID, SUBMIT_ID, protocol_id_for_skill, public_graph)


def install_skill_metadata():
    from core.beichen_hub.capabilities import packages, registry
    from mobile_sequence_authoring import PACKAGE_ID, install_sequence_authoring_metadata

    if getattr(registry, "_android_skill_metadata_installed", False):
        return
    install_sequence_authoring_metadata()
    original = registry.metadata_for_capability
    direct = {LIST_ID, DESCRIBE_ID}
    packages.D0_CAPABILITY_IDS |= direct

    @wraps(original)
    def metadata(definition):
        found = original(definition)
        if definition.capability_id in direct | {INVOKE_ID, SUBMIT_ID}:
            found.update(package_id=PACKAGE_ID, foundational=definition.capability_id in direct,
                access_profile=CapabilityAccessProfile.EFFECTFUL if definition.capability_id == INVOKE_ID
                else CapabilityAccessProfile.SENSITIVE_READ,
                behavior_path=("Skill", definition.capability_id.rsplit(".", 1)[-1]))
        if definition.capability_id.startswith("beichen.skill.authoring."):
            found["behavior_path"] = ("Skill authoring", definition.capability_id.rsplit(".", 1)[-1])
        return found

    metadata.android_skill_metadata = True
    registry.metadata_for_capability = metadata
    # Keep the stored package ID for existing directory pins, not its obsolete label.
    registry.BECHEN_CAPABILITY_PACKAGES = tuple(
        item.model_copy(update={"display_name": "Skill 管理工具", "description": "发现、精读、调用和管理 Skill。"})
        if item.package_id == PACKAGE_ID else item for item in registry.BECHEN_CAPABILITY_PACKAGES)
    registry._android_skill_metadata_installed = True


def _page(catalog, arguments):
    cards = catalog.cards(include_on_request=arguments.get("include_on_request", False),
        include_disabled=arguments.get("include_disabled", False))
    cursor, limit = arguments.get("cursor", 0), arguments.get("limit", 20)
    remaining = cursor + limit < len(cards)
    return {"skills": [{key: value for key, value in item.items() if key != "definition_ref"}
             for item in cards[cursor:cursor + limit]],
        "total": len(cards), "truncated": remaining, "next_cursor": cursor + limit if remaining else None}


class _SkillHandler:
    def __init__(self, catalog, runtime, delegate, capability_id):
        self.catalog, self.runtime, self.delegate, self.capability_id = catalog, runtime, delegate, capability_id

    def execute(self, arguments, context):
        if self.capability_id == LIST_ID:
            return _page(self.catalog, arguments)
        owner = self.runtime.android_disclosure_owner
        if self.capability_id == DESCRIBE_ID:
            return owner.describe_skill(arguments["skill_id"], context,
                arguments=arguments, capability_id=self.capability_id)
        identifier = protocol_id_for_skill(arguments["skill_id"])
        if identifier.startswith("android:skill:"):
            binding = self.catalog.managed_route(identifier)
            owner.assert_managed_admission(identifier, binding, context)
            value = arguments.get("input", {})
            if not Draft202012Validator(binding.input_schema).is_valid(value):
                raise HubRuntimeError("mobile.skill.input_invalid", "Use this Skill's disclosed input schema.")
            result = binding.execute(value, context, "skill:" + str(context.current_execution_id), context.is_cancelled)
            return replace(result, output={"skill_id": identifier, "skill_version": binding.owner_version,
                "status": "completed", "output": result.output})
        adapted = {"protocol_id": identifier, "input": arguments.get("input", {})}
        with owner.admission(identifier, context, adapted["input"]):
            result = self.delegate.execute(adapted, context)
        return _public_result(result)


def _public_result(result):
    if isinstance(result, CapabilityHandlerResult) and isinstance(result.output, dict):
        return replace(result, output=public_graph(result.output))
    return public_graph(result) if isinstance(result, dict) else result


def skill_registration(registration, app):
    source = registration.definition
    identifier = FOUNDATION_SKILL_IDS[source.capability_id]
    runtime = app.sequence_runtime
    if identifier == LIST_ID:
        schema = {"type": "object", "properties": {
            "include_on_request": {"type": "boolean"}, "include_disabled": {"type": "boolean"},
            "cursor": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, "additionalProperties": False}
        description = "列出官方、用户发布及受管 Skill；默认只列已启用项。可按需包含未启用项。目录不授予调用权限。"
    else:
        schema = {"type": "object", "properties": {"skill_id": source.input_schema["properties"]["protocol_id"]},
            "required": ["skill_id"], "additionalProperties": False}
        if identifier == DESCRIBE_ID:
            description = "精读一个确切 Skill 的完整定义与输入约定。读取不授权其依赖工具、MCP 或副作用。"
        else:
            schema["properties"]["input"] = {"type": "object", "description": "按该 Skill 的输入 schema 提交。"}
            description = "调用本轮已精读的 Skill；执行仍由原 owner、审批和回执约束。含表单的 Skill 必须作为本轮唯一工具调用。"
    delegate = registration.handler
    if identifier == INVOKE_ID:
        from mobile_sequence_frontend import _FrontendInvokeHandler
        delegate = _FrontendInvokeHandler(delegate, runtime, read_only=False)
    definition = source.model_copy(update={"capability_id": identifier, "llm_name": identifier.replace(".", "_"),
        "input_schema": schema, "description": description, "foundational": identifier in {LIST_ID, DESCRIBE_ID},
        "side_effect": CapabilitySideEffect.EXTERNAL if identifier == INVOKE_ID else CapabilitySideEffect.READ})
    return replace(registration, definition=definition,
        handler=_SkillHandler(app.mobile_skill_catalog, runtime, delegate, identifier))


def frontend_skill_submission_registrations(runtime):
    from mobile_sequence_frontend_submit import frontend_submission_registrations

    class _Submit:
        def __init__(self, delegate):
            self.delegate = delegate

        def execute(self, arguments, context):
            return _public_result(self.delegate.execute(arguments, context))

    registration, = frontend_submission_registrations(runtime)
    definition = registration.definition.model_copy(update={"description":
        "Submit one structured value for the current explicitly human-delegated Skill input. "
        "Read its frozen question/schema first. It must be the only tool call in the model output. "
        "It neither starts a Skill nor authorizes any downstream effect."})
    return (replace(registration, definition=definition, handler=_Submit(registration.handler)),)


def install_frontend_skill_contract():
    # The workspace's original frontend owners share these routing constants.
    # Their consent, grant, cursor and journal checks remain untouched.
    import mobile_sequence_frontend as frontend
    import mobile_sequence_frontend_submit as submit
    frontend.INVOKE_IDS = INVOCATION_IDS
    submit.SUBMIT_ID, submit.SUBMIT_NAME = SUBMIT_ID, SUBMIT_ID.replace(".", "_")


def install_skill_frontend_runner(runner, runtime):
    from mobile_sequence_frontend import install_sequence_frontend_runner
    from mobile_sequence_nodes import _json

    install_sequence_frontend_runner(runner, runtime)
    original_save = runner._save

    @wraps(original_save)
    def save(lease, session):
        # The shared frontend saves the updated input result before re-waiting or appending it to history.
        pending = session.pending
        result = pending.tool_result if isinstance(pending, AgentPendingInput) else None
        if (result is not None and result.capability_id in {INVOKE_ID, SUBMIT_ID}
                and isinstance(result.output, dict) and "protocol_id" in result.output):
            output = public_graph(result.output)
            result = result.model_copy(update={"output": output, "result_bytes": len(_json(output).encode("utf-8"))})
            session = session.model_copy(update={"pending": pending.model_copy(update={"tool_result": result})})
        return original_save(lease, session)

    runner._save = save
    executor = runner._capability_executor
    original = executor.execute_ordered

    @wraps(original)
    def ordered(calls, *, catalog, context, prepared_requests=None, prepared_from_index=None):
        if len(calls) > 1:
            definition = next((item for item in catalog.capabilities if item.capability_id == INVOKE_ID), None)
            for call in calls:
                identifier = call.arguments.get("skill_id") if definition is not None and call.tool_name == definition.llm_name else None
                try:
                    waits = isinstance(identifier, str) and runtime.can_wait(protocol_id_for_skill(identifier))
                except (HubRuntimeError, KeyError, ValueError):
                    waits = False
                if waits:
                    return executor.reject_ordered(calls, catalog=catalog, context=context,
                        status=ToolExecutionStatus.FAILED, code="HUB-AGENT-PROTOCOL-INVALID",
                        message="A Skill containing a frontend form must be the only tool call in its model output.")
        return original(calls, catalog=catalog, context=context, prepared_requests=prepared_requests,
            prepared_from_index=prepared_from_index)

    executor.execute_ordered = ordered
