"""Public Android Skill identities; stored protocol identities remain unchanged."""

LIST_ID = "beichen.skill.list"
DESCRIBE_ID = "beichen.skill.describe"
INVOKE_ID = "beichen.skill.invoke"
SUBMIT_ID = "beichen.skill.submit_frontend_input"
GUIDANCE_READER_ID = "beichen.skill.read_guide"
AUTHORING_PREFIX = "beichen.skill.authoring."
MATERIAL_PREFIX = "beichen.skill.material."
SEQUENCE_AUTHORING_GUIDE_ID = "beichen.sequence.authoring_guide"
SKILL_AUTHORING_GUIDE_ID = "beichen.skill.authoring_guide"

HISTORICAL_INVOKE_IDS = frozenset({"beichen.sequence.run_protocol", "beichen.protocol_registry.invoke"})
HISTORICAL_DESCRIBE_IDS = frozenset({"beichen.sequence.describe_protocol", "beichen.protocol_registry.describe"})
HISTORICAL_SUBMIT_ID = "beichen.protocol_registry.submit_frontend_input"
HISTORICAL_GUIDANCE_READER_ID = "beichen.sequence.read_guide"
INVOCATION_IDS = HISTORICAL_INVOKE_IDS | {INVOKE_ID}

FOUNDATION_SKILL_IDS = {
    "beichen.sequence.list_protocols": LIST_ID,
    "beichen.sequence.describe_protocol": DESCRIBE_ID,
    "beichen.sequence.run_protocol": INVOKE_ID,
}

HISTORICAL_TOOL_IDS = {**FOUNDATION_SKILL_IDS,
    "beichen.protocol_registry.list": LIST_ID,
    "beichen.protocol_registry.describe": DESCRIBE_ID,
    "beichen.protocol_registry.invoke": INVOKE_ID,
    HISTORICAL_SUBMIT_ID: SUBMIT_ID,
    HISTORICAL_GUIDANCE_READER_ID: GUIDANCE_READER_ID,
    "beichen.sequence.material.describe": MATERIAL_PREFIX + "describe",
    "beichen.sequence.material.use": MATERIAL_PREFIX + "use",
}


def protocol_id_for_skill(skill_id):
    if skill_id == SKILL_AUTHORING_GUIDE_ID:
        return SEQUENCE_AUTHORING_GUIDE_ID
    return SKILL_AUTHORING_GUIDE_ID if skill_id == "user:" + SKILL_AUTHORING_GUIDE_ID else skill_id


def skill_id_for_protocol(protocol_id):
    if protocol_id == SEQUENCE_AUTHORING_GUIDE_ID:
        return SKILL_AUTHORING_GUIDE_ID
    return "user:" + protocol_id if protocol_id == SKILL_AUTHORING_GUIDE_ID else protocol_id


def public_graph(value):
    """Project the graph's top-level names, not its node contracts or hashes."""
    fields = {"protocol_id": "skill_id", "protocol_name": "skill_name", "protocol_version": "skill_version"}
    return {fields.get(key, key): skill_id_for_protocol(item) if key == "protocol_id" else item
        for key, item in value.items()}
