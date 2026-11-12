"""Android's typed local business adapter over the original Beichen tools."""
from __future__ import annotations

import copy
import re
from jsonschema import Draft202012Validator
from core.beichen_hub.capabilities import yichen_gateway as gateway
from core.beichen_hub.errors import HubRuntimeError, HUB_CAPABILITY_ARGUMENTS_INVALID
from xingshi_projection import timestamp_millis


BUSINESS_MUTATION_ACTIONS = {**gateway.XINGSHI_BUSINESS_MUTATION_ACTIONS,
    "relationship_records": ("create", "update", "delete")}
ACTION_DISPOSITIONS = {"create": "created", "update": "updated", "delete": "deleted",
    "retire": "retired", "membership_attach": "membership_attached",
    "membership_update": "membership_updated", "membership_detach": "membership_detached"}
UPDATE_ACTIONS = frozenset(("update", "membership_update"))
REMOVAL_ACTIONS = frozenset(("delete", "retire"))
PID_PATTERN = r"^PID_[0-9A-HJKMNP-TV-Z]{26}$"
MUTATION_ID_PATTERN = r"^business_[0-9a-f]{32}$"
JOURNALS = frozenset(("weekly_journals", "monthly_journals", "yearly_journals"))
_CLEARABLE = {
    "event_records": ("notes", "score"),
    "cognition_records": ("notes", "score", "tags", "classification_basis", "short_summary", "domain", "action_hint"),
    "temporary_knowledge": ("classification_basis", "notes", "tags"),
    "social_organizations": ("perception", "member_notes", "acquaintance_notes", "memo", "tags"),
    "monthly_journals": ("last_month_plan_review", "new_month_plan"),
}
# The current shared gateway's machine selectors are never profile facts. The
# owner also retains the frozen Android validator's existing field restrictions.
MACHINE_IDENTITY_ATTRIBUTE_KEYS = frozenset((
    "account_id", "account_ids", "account_key", "channel_account_id", "ingress_domain",
    "person_id", "qq_id", "stable_endpoint", "yichen_native_principal_id",
))


def business_mutation_branch(dataset, action):
    branch = copy.deepcopy(gateway._xingshi_business_mutation_branch(dataset, action))
    fields = branch["properties"]
    if dataset in JOURNALS:
        fields["source_refs"]["minItems"] = 0
    if dataset == "relationship_records" and action != "create":
        fields["person_id"]["pattern"] = PID_PATTERN
    if "payload" not in fields:
        return branch
    payload = fields["payload"]
    patch = payload["properties"]
    clearable = (("notes",) if action == "membership_update"
        else _CLEARABLE.get(dataset, ()) if action == "update" else ())
    if clearable:
        patch["clear_fields"] = {"type": "array", "minItems": 1,
            "maxItems": len(clearable), "uniqueItems": True,
            "items": {"type": "string", "enum": list(clearable)}}
    if action == "membership_update":
        payload["anyOf"].append({"required": ["clear_fields"]})
    if dataset == "relationship_records":
        patch["objective_identity_attributes"]["propertyNames"]["not"] = {
            "enum": sorted(MACHINE_IDENTITY_ATTRIBUTE_KEYS)}
        if action == "create":
            # Preserve Android's ability to leave unknown facts unasserted.
            payload["required"] = ["objective_identity_attributes"]
            patch["channel_identities"]["minItems"] = 0
            patch.pop("clear_temporary_notes")
        else:
            patch["remove_objective_identity_attribute_keys"] = {
                "type": "array", "minItems": 1, "maxItems": 128, "uniqueItems": True,
                "items": {"type": "string", "maxLength": 160,
                    "pattern": r"^[^\x00]*[^\s\x00][^\x00]*$",
                    "not": {"enum": sorted(MACHINE_IDENTITY_ATTRIBUTE_KEYS)}},
            }
        patch["person_relationships"]["items"]["properties"]["target_person_id"]["pattern"] = PID_PATTERN
        account = patch["channel_identities"]["items"]
        account["properties"]["channel"] = {"type": "string", "minLength": 1, "maxLength": 128,
            "description": "Android reference-only channel name; not a login or trusted source."}
        account["required"] = ["action", "channel_account_id"]
        account["oneOf"] = [
            {"required": ["channel"], "not": {"anyOf": [
                {"required": ["ingress_domain"]}, {"required": ["stable_endpoint"]}]}},
            {"required": ["ingress_domain", "stable_endpoint"], "not": {"required": ["channel"]}},
        ]
        account["properties"]["nicknames"].pop("uniqueItems", None)
    return branch


def business_mutation_input_schema():
    return {"type": "object", "oneOf": [business_mutation_branch(dataset, action)
        for dataset, actions in BUSINESS_MUTATION_ACTIONS.items() for action in actions]}


def business_mutation_output_schema():
    schema = gateway._xingshi_business_mutation_output_schema()
    schema["properties"]["disposition"]["enum"].append("unchanged")
    return schema


def _invalid(reason):
    raise HubRuntimeError(HUB_CAPABILITY_ARGUMENTS_INVALID, reason)


def normalize_business_mutation(arguments):
    if not isinstance(arguments, dict):
        _invalid("Xingshi business mutation requires a typed object.")
    dataset, action = arguments.get("dataset"), arguments.get("action")
    if (not isinstance(dataset, str) or not isinstance(action, str)
            or action not in BUSINESS_MUTATION_ACTIONS.get(dataset, ())):
        _invalid("Xingshi business mutation requires one allowlisted dataset and action.")
    if not Draft202012Validator(business_mutation_branch(dataset, action)).is_valid(arguments):
        _invalid("Xingshi business mutation must match its exact typed dataset/action request.")
    result = copy.deepcopy(arguments)
    patch = result.get("payload", {})
    if set(patch.get("clear_fields", ())).intersection(patch):
        _invalid("Xingshi mutation cannot set and clear the same field.")
    if set(patch.get("remove_objective_identity_attribute_keys", ())).intersection(
            patch.get("objective_identity_attributes", {})):
        _invalid("Xingshi relationship patch cannot set and remove the same objective attribute.")
    source_groups = [result["source_refs"], *[edge["source_refs"]
        for edge in patch.get("person_relationships", [])]]
    reason = arguments["reason"].strip()
    if not reason or any(not gateway._is_xingshi_source_ref(ref) for refs in source_groups for ref in refs):
        _invalid("Xingshi business mutation requires a concrete reason and real source IDs.")
    result["reason"] = reason
    result["source_refs"].sort()
    if action != "create":
        result["expected_modified_at"] = gateway._normalize_xingshi_modified_at(result["expected_modified_at"])
    return result


def validate_business_mutation_response(response, payload):
    def invalid():
        return gateway._invalid_gateway_response("YiChen Xingshi business mutation returned an invalid receipt.")

    if not Draft202012Validator(business_mutation_output_schema()).is_valid(response):
        raise invalid()
    dataset, action = payload["dataset"], payload["action"]
    if (response["dataset"], response["action"]) != (dataset, action):
        raise invalid()
    unchanged = action in UPDATE_ACTIONS and response["disposition"] == "unchanged"
    if response["disposition"] != ACTION_DISPOSITIONS[action] and not unchanged:
        raise invalid()
    person = response["person_id"]
    if dataset == "relationship_records":
        if (not isinstance(person, str) or not re.fullmatch(PID_PATTERN, person)
                or response["record_id"] != person
                or (action != "create" and person != payload["person_id"])):
            raise invalid()
    elif person is not None or (action != "create" and response["record_id"] != payload["record_id"]):
        raise invalid()
    modified = response["modified_at"]
    if action in REMOVAL_ACTIONS:
        if modified is not None:
            raise invalid()
    else:
        if not gateway._is_xingshi_modified_at(modified):
            raise invalid()
        if action != "create":
            before = timestamp_millis(payload["expected_modified_at"])
            after = timestamp_millis(modified)
            if (unchanged and after != before) or (not unchanged and after <= before):
                raise invalid()
    return response
