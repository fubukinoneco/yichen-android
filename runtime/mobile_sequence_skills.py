"""A release-published local skill, not a model or an arbitrary Markdown engine."""
from importlib import resources

from core.beichen_hub.contracts import ProtocolDisclosure, ProtocolInterfaceCard, ProtocolInterfaceKind
from mobile_sequence_nodes import SkillDefinition


QUERY_SKILL_REF = "android.skills.prepare_search_query"
QUERY_SKILL_OWNER = "android.sequence.prepare_search_query"
_QUERY_SKILL_SHA256 = "e2866255843625dca77f6b3963bc8ff17053fc13bb82d6e7733b766cdeb186f2"


def query_skill_card():
    properties = {
        "query": {"type": "string", "minLength": 1, "maxLength": 512, "pattern": "\\S"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 10},
    }
    return ProtocolInterfaceCard(
        kind=ProtocolInterfaceKind.SKILL, ref_id=QUERY_SKILL_REF,
        display_name="Prepare Search Query", version="0.1.0",
        description="Validate only the task query and limit; do not append private context.",
        source="android_sequence_release", disclosure=ProtocolDisclosure.CORE,
        permission_scope="sequence.local_data_transform",
        input_schema={"type": "object", "properties": properties,
                      "required": ["query"], "additionalProperties": False},
        output_schema={"type": "object", "properties": properties,
                       "required": ["query", "limit"], "additionalProperties": False},
        metadata={"instructions_source": "mobile_sequence_assets/search_query/SKILL.md",
                  "execution_owner": QUERY_SKILL_OWNER, "effect_profile": "pure_data_transform"},
    )


def published_query_skill():
    raw = resources.files("mobile_sequence_assets").joinpath("search_query", "SKILL.md").read_bytes()
    return SkillDefinition.from_published_bytes(raw, query_skill_card(), source_sha256=_QUERY_SKILL_SHA256)


class PrepareSearchQuerySkillOwner:
    def execute(self, definition, arguments, *, owner_context, operation_id, cancellation_check):
        del owner_context, operation_id
        if definition.source_sha256 != _QUERY_SKILL_SHA256:
            raise ValueError("Search query owner requires its published fixed instructions")
        if cancellation_check():
            raise RuntimeError("Search query preparation was cancelled")
        return {"query": arguments["query"].strip(), "limit": arguments.get("limit", 5)}
