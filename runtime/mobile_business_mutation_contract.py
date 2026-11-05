"""Android's typed cognitive-person extension, not a login or governance API."""
from __future__ import annotations

import copy
import re
from types import FunctionType
from jsonschema import Draft202012Validator
from core.beichen_hub.capabilities import yichen_gateway as gateway
from core.beichen_hub.errors import HubRuntimeError, HUB_CAPABILITY_ARGUMENTS_INVALID


BUSINESS_MUTATION_ACTIONS = {**gateway.XINGSHI_BUSINESS_MUTATION_ACTIONS,
    "relationship_records": ("create", "update")}


def person_create_branch():
    branch = copy.deepcopy(gateway._xingshi_business_mutation_branch("relationship_records", "create"))
    payload = branch["properties"]["payload"]
    payload["required"] = ["objective_identity_attributes"]
    # Unknown facts remain absent; no caller-supplied PID, permissions or login bindings.
    payload["properties"].pop("channel_identities")
    payload["properties"].pop("clear_temporary_notes")
    return _optional_sources(branch)


def _optional_sources(schema):
    if isinstance(schema, dict):
        properties = schema.get("properties", {})
        if "source_refs" in properties:
            properties["source_refs"].pop("minItems", None)
            properties["source_refs"]["description"] = (
                "Optional exact supporting source IDs; omit or pass [] when not needed. "
                "Do not invent or search only to fill references.")
            if "required" in schema:
                schema["required"] = [key for key in schema["required"] if key != "source_refs"]
        for value in schema.values():
            _optional_sources(value)
    elif isinstance(schema, list):
        for value in schema:
            _optional_sources(value)
    return schema


def business_mutation_branch(dataset, action):
    if dataset == "relationship_records" and action == "create":
        return person_create_branch()
    branch = copy.deepcopy(gateway._xingshi_business_mutation_branch(dataset, action))
    return branch if dataset == "event_records" else _optional_sources(branch)


def adapt_business_mutation_schema(schema):
    schema = copy.deepcopy(schema)
    for branch in schema.get("oneOf", []):
        if branch.get("properties", {}).get("dataset", {}).get("const") != "event_records":
            _optional_sources(branch)
    return schema


_normalize_original = FunctionType(gateway._normalize_xingshi_business_mutation.__code__,
    {**gateway._normalize_xingshi_business_mutation.__globals__,
        "_xingshi_business_mutation_branch": business_mutation_branch}, "_normalize_android_business_mutation")


def normalize_business_mutation(arguments):
    arguments = copy.deepcopy(arguments)
    if arguments.get("dataset") != "event_records":
        arguments.setdefault("source_refs", [])
        for edge in (arguments.get("payload") or {}).get("person_relationships", []):
            edge.setdefault("source_refs", [])
    if arguments.get("dataset") != "relationship_records" or arguments.get("action") != "create":
        return _normalize_original(arguments)
    if next(Draft202012Validator(person_create_branch()).iter_errors(arguments), None) is not None:
        raise HubRuntimeError(HUB_CAPABILITY_ARGUMENTS_INVALID,
            "人物创建须按真实陈述填写认识字段；未知身份属性保持空对象，不能指定 PID、权限或登录账号。")
    source_groups = [arguments["source_refs"], *[edge["source_refs"]
        for edge in arguments["payload"].get("person_relationships", [])]]
    reason = arguments["reason"].strip()
    if not reason or any(not gateway._is_xingshi_source_ref(ref) for refs in source_groups for ref in refs):
        raise HubRuntimeError(HUB_CAPABILITY_ARGUMENTS_INVALID,
            "人物创建须提供具体理由；如填写来源，只用真实编号，不猜测来源。")
    return {**copy.deepcopy(arguments), "reason": reason}


def validate_person_create_response(response, payload):
    person = response.get("person_id")
    if (not isinstance(person, str) or re.fullmatch(r"PID_[0-9A-HJKMNP-TV-Z]{26}", person) is None
            or response.get("record_id") != person):
        raise gateway._invalid_gateway_response("Android person creation returned an invalid allocated PID.")
    # Reuse the original exact receipt/disposition/timestamp validator, with the
    # allocated target known only after creation; this is not a caller-selected ID.
    return gateway._validate_xingshi_business_mutation_response(response, {**payload, "person_id": person})
