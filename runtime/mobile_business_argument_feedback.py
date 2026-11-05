"""Bounded schema diagnostics for model presentation, never execution policy."""
from itertools import islice

from jsonschema import Draft202012Validator


_CAPABILITY = "beichen.xingshi.mutate_business"
_RULES = frozenset(("type", "required", "additionalProperties", "minProperties",
    "maxProperties", "minItems", "maxItems", "uniqueItems", "minLength",
    "maxLength", "minimum", "maximum", "pattern", "enum", "const", "not",
    "oneOf", "anyOf", "propertyNames"))


def _field_names(schema):
    names = set(schema.get("properties", {}))
    for child in schema.get("properties", {}).values():
        names.update(_field_names(child))
    if isinstance(schema.get("items"), dict):
        names.update(_field_names(schema["items"]))
    for kind in ("oneOf", "anyOf", "allOf"):
        for child in schema.get(kind, []):
            names.update(_field_names(child))
    return names


def _safe_path(branch, path):
    # Arbitrary objective-attribute/channel-attribute keys can contain secrets.
    parts, schema = [], branch
    for part in path:
        if isinstance(part, int):
            parts.append(part if 0 <= part <= 1024 else "*")
            schema = schema.get("items", {})
        elif part in schema.get("properties", {}):
            parts.append(part)
            schema = schema["properties"][part]
        else:
            parts.append("*")
            schema = schema.get("additionalProperties", {})
        if not isinstance(schema, dict):
            schema = {}
    return parts


def business_argument_feedback(call, result, catalog):
    """Explain only proven schema failures in the exact executed catalog."""
    if (catalog is None or result.capability_id != _CAPABILITY
            or result.status.value != "failed"
            or result.error_code != "HUB-CAPABILITY-ARGUMENTS-INVALID"
            or call.tool_call_id != result.tool_call_id
            or call.provider_call_id != result.provider_call_id
            or call.tool_name != result.llm_name
            or result.catalog_generation != catalog.generation
            or result.catalog_hash != catalog.catalog_hash):
        return None
    definition = next((item for item in catalog.capabilities
        if item.capability_id == _CAPABILITY and item.llm_name == call.tool_name), None)
    if definition is None or _CAPABILITY not in catalog.provider_capability_ids:
        return None
    arguments = call.arguments
    branches = [branch for branch in definition.input_schema.get("oneOf", [])
        if all(arguments.get(key) == branch.get("properties", {}).get(key, {}).get("const")
            for key in ("dataset", "action"))]
    if len(branches) != 1:
        return None
    branch = branches[0]
    errors = list(islice(Draft202012Validator(branch).iter_errors(arguments), 7))
    if not errors:
        return None
    known_names = _field_names(definition.input_schema)
    issues = []
    for error in errors[:6]:
        rule = error.validator
        if rule not in _RULES:
            continue
        issue = {"path": _safe_path(branch, error.absolute_path), "rule": rule}
        properties = error.schema.get("properties", {})
        if rule == "required" and isinstance(error.instance, dict):
            issue["missing_fields"] = [name for name in error.validator_value
                if name in properties and name not in error.instance][:16]
        elif rule == "additionalProperties" and isinstance(error.instance, dict):
            extra = set(error.instance) - set(properties)
            issue["unexpected_known_fields"] = sorted(extra & known_names)[:16]
            issue["other_field_count"] = len(extra - known_names)
            issue["allowed_fields"] = list(properties)[:16]
        elif rule == "type":
            issue["expected_type"] = error.validator_value
        elif rule in {"oneOf", "anyOf"}:
            alternatives = [[name for name in child.get("required", []) if name in properties]
                for child in error.validator_value]
            if any(alternatives):
                issue["required_field_alternatives"] = alternatives[:4]
                issue["guidance"] = "Use exactly one alternative; do not mix mutually exclusive forms." if rule == "oneOf" else "At least one alternative is required."
        elif rule == "not":
            issue["incompatible_fields"] = [name for name in error.validator_value.get("required", [])
                if name in properties][:16]
        elif rule in {"minProperties", "maxProperties", "minItems", "maxItems",
                "minLength", "maxLength", "minimum", "maximum"}:
            issue["limit"] = error.validator_value
        if rule in {"pattern", "anyOf"} and "source_refs" in issue["path"]:
            issue["guidance"] = "Use a real memory ID or explicitly returned resolvable alias, not message/run/info IDs."
        if issue not in issues:
            issues.append(issue)
    if not issues:
        return None
    return {"dataset": branch["properties"]["dataset"]["const"],
        "action": branch["properties"]["action"]["const"], "issues": issues,
        "more_issues": len(errors) > 6,
        "guidance": "Use this dataset/action branch's required list; optional fields may be omitted. "
            "Do not copy a read DTO, invent values, remove CAS, or automatically retry."}
