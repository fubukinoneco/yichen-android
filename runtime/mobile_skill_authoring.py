"""Skill authoring projection over the existing candidate and approval owners."""
from copy import deepcopy
from dataclasses import replace
import json
import time

from core.beichen_hub.capabilities.provider import CapabilityHandlerResult, CapabilityRegistration, ToolExecutionContext
from jsonschema import Draft202012Validator
from mobile_sequence_authoring import IDS, MobileSequenceAuthoringProvider, _Guard, _reject
from mobile_skill_contract import AUTHORING_PREFIX, SKILL_AUTHORING_GUIDE_ID, protocol_id_for_skill, public_graph


_HISTORICAL_PREFIX = "beichen.sequence.authoring."
_IDENTIFIED_OPERATIONS = {"lifecycle", "set_enabled", "remove", "materials_capture"}
_GRAPH_FIELDS = {"skill_id": "protocol_id", "skill_name": "protocol_name"}


def _wording(value):
    return (value.replace("sequence_authoring_", "beichen_skill_authoring_")
        .replace("sequence_materials_describe/use", "beichen_skill_material_describe / beichen_skill_material_use")
        .replace("sequence_materials_describe", "beichen_skill_material_describe")
        .replace("sequence_materials_use", "beichen_skill_material_use")
        .replace("beichen_describe_capability(target_kind=ability_protocol) or protocol_registry.describe",
                 "beichen_skill_describe(skill_id=...) or beichen_describe_capability(target_kind=skill)")
        .replace("protocol_id/version/definition_hash", "skill_id/version/definition_hash")
        .replace("published protocol's", "published Skill's")
        .replace("before invoking an ability", "before invoking a Skill")
        .replace("Before invoking an ability", "Before invoking a Skill")
        .replace("using the original full AbilityProtocol schema", "using the full Skill graph schema")
        .replace("The original full AbilityProtocol schema", "The full Skill graph schema")
        .replace("Sequence production candidate", "Skill production candidate")
        .replace("Sequence interfaces/protocols", "Skill graph interfaces")
        .replace("Sequence", "Skill").replace("序轨", "Skill"))


def install_skill_authoring_contract():
    import mobile_sequence_authority as authority

    IDS.update({AUTHORING_PREFIX + operation: operation for key, operation in tuple(IDS.items())
        if key.startswith(_HISTORICAL_PREFIX)})
    original = authority.authoring_operation
    if not getattr(original, "android_skill_authoring", False):
        def operation(capability_id):
            return "put_mcp" if capability_id == AUTHORING_PREFIX + "put_mcp" else original(capability_id)
        operation.android_skill_authoring = True
        authority.authoring_operation = operation


def _rename_schema_fields(schema, fields):
    properties = schema.get("properties", {})
    schema["properties"] = {fields.get(key, key): value for key, value in properties.items()}
    if "required" in schema:
        schema["required"] = [fields.get(key, key) for key in schema["required"]]


def _public_schema(operation, original):
    schema = deepcopy(original)
    if operation == "save_candidate":
        graph = schema["properties"]["definition"]
        _rename_schema_fields(graph, {original: public for public, original in _GRAPH_FIELDS.items()})
        graph["title"] = "SkillGraph"
        graph["properties"]["skill_id"] = {"anyOf": [graph["properties"]["skill_id"],
            {"const": "user:" + SKILL_AUTHORING_GUIDE_ID}]}
        graph["properties"]["skill_name"]["title"] = "Skill Name"
    elif operation in _IDENTIFIED_OPERATIONS:
        _rename_schema_fields(schema, {"protocol_id": "skill_id"})
        for choice in schema.get("oneOf", ()):
            if "required" in choice:
                choice["required"] = ["skill_id" if key == "protocol_id" else key for key in choice["required"]]
    return schema


def _arguments(operation, value):
    if operation == "save_candidate":
        definition = {_GRAPH_FIELDS.get(key, key): protocol_id_for_skill(item) if key == "skill_id" else item
            for key, item in value["definition"].items()}
        return {**value, "definition": definition}
    if operation in _IDENTIFIED_OPERATIONS and "skill_id" in value:
        return {("protocol_id" if key == "skill_id" else key): protocol_id_for_skill(item) if key == "skill_id" else item
            for key, item in value.items()}
    return value


def _result(operation, value):
    if isinstance(value, CapabilityHandlerResult):
        return replace(value, output=_result(operation, value.output))
    if not isinstance(value, dict):
        return value
    result = public_graph(value)
    if operation == "inspect_candidate" and isinstance(result.get("definition"), dict):
        result["definition"] = public_graph(result["definition"])
    if operation == "lifecycle":
        result["items"] = [public_graph(item) for item in result["items"]]
        result["skill_generation"] = result.pop("protocol_generation")
    for key in ("current", "previous"):
        if isinstance(result.get(key), dict) and "protocol_id" in result[key]:
            result[key] = public_graph(result[key])
    return result


class _SkillAuthoringHandler:
    def __init__(self, provider, operation):
        self.provider, self.operation = provider, operation

    def execute(self, arguments, context):
        provider = self.provider
        # Verify the actual public Executor request and approval before translating
        # arguments. The original provider records that exact request in its proof.
        if not isinstance(context, ToolExecutionContext) or context.current_execution_id is None:
            _reject("execution_binding_invalid")
        with provider._admission_lock:
            ticket = provider._admissions.pop(str(context.current_execution_id), None)
        if (ticket is None or time.monotonic() - ticket.issued_at > 90
                or ticket.request.arguments != arguments or ticket.request.run_id != context.run_id
                or ticket.request.invocation_id != context.invocation_id
                or ticket.root_event != context.root_event or ticket.caller != context.governance_caller_binding
                or ticket.runtime_generation != context.runtime_generation or ticket.confirmation != context.confirmation_grant
                or ticket.request.capability_id != AUTHORING_PREFIX + self.operation):
            _reject("execution_binding_invalid")
        with provider._mutation_lock:
            provider._check(ticket, context)
            return _result(self.operation, provider._execute(self.operation,
                _arguments(self.operation, arguments), context, ticket))


def make_skill_authoring_provider(*args, **kwargs):
    # Activation checks the exact original authoritative owner type and host.
    provider = MobileSequenceAuthoringProvider(*args, **kwargs)
    provider.definitions = {operation: definition.model_copy(update={
        "capability_id": AUTHORING_PREFIX + operation, "llm_name": "beichen_skill_authoring_" + operation,
        "input_schema": _public_schema(operation, definition.input_schema),
        "description": _wording(definition.description),
    }) for operation, definition in provider.definitions.items()}
    provider._validators = {operation: Draft202012Validator(definition.input_schema)
        for operation, definition in provider.definitions.items()}
    original_subject, original_guide, original_authorize = provider._subject, provider._guide, provider.authorize

    def load():
        return tuple(CapabilityRegistration(definition, _SkillAuthoringHandler(provider, operation), _Guard(provider))
            for operation, definition in provider.definitions.items())

    def subject(operation, request):
        adapted = request.model_copy(update={"arguments": _arguments(operation, request.arguments)})
        return "\n".join(json.dumps(public_graph(json.loads(line)), ensure_ascii=False, separators=(",", ":"))
            if line.startswith("{") else _wording(line)
            for line in original_subject(operation, adapted).split("\n"))

    def guide(section):
        result = original_guide(section)
        result["manual"] = SKILL_AUTHORING_GUIDE_ID
        result["instructions"] = [_wording(line) for line in result["instructions"]]
        if result.get("local_skill_authoring") is not None:
            result["local_skill_authoring"]["restrictions_scope"] = "beichen_skill_authoring_put_skill_only"
        return result

    def authorize(request, definition, context, *, admit):
        decision = original_authorize(request, definition, context, admit=admit)
        return decision.model_copy(update={"message": _wording(decision.message)}) if decision.message else decision

    provider.load, provider._subject, provider._guide, provider.authorize = load, subject, guide, authorize
    return provider
