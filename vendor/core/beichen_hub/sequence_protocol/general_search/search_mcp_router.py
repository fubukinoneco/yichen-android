"""MCP routing prompt builder for the General Search sequence protocol."""

from __future__ import annotations

from typing import Any


SEARCH_MCP_TABLE: list[dict[str, Any]] = [
    {
        "id": "web.search_query",
        "kind": "mcp",
        "use_when": (
            "General web lookup, current information, news, official pages, "
            "or broad source discovery."
        ),
        "call_shape": {
            "search_query": [
                {
                    "q": "<search terms>",
                    "recency": "<optional days>",
                    "domains": "<optional source domains>",
                }
            ],
            "response_length": "short|medium|long",
        },
        "notes": [
            "Use source/domain filters for official documentation or high-precision checks.",
            "Open primary sources after search when accuracy matters.",
        ],
    },
    {
        "id": "web.open",
        "kind": "mcp",
        "use_when": "Open a known URL or a search result ref_id for exact reading.",
        "call_shape": {
            "open": [
                {
                    "ref_id": "<url or search result ref_id>",
                    "lineno": "<optional line number>",
                }
            ]
        },
        "notes": ["Use after search_query before citing or relying on a specific source."],
    },
    {
        "id": "web.find",
        "kind": "mcp",
        "use_when": "Find a phrase inside a page already opened by web.open.",
        "call_shape": {
            "find": [
                {
                    "ref_id": "<opened page ref_id>",
                    "pattern": "<text to find>",
                }
            ]
        },
        "notes": ["Use for long documentation pages or large reports."],
    },
    {
        "id": "web.image_query",
        "kind": "mcp",
        "use_when": "Find image sources or visual references, not factual text.",
        "call_shape": {
            "image_query": [
                {
                    "q": "<image search terms>",
                    "recency": "<optional days>",
                    "domains": "<optional domains>",
                }
            ]
        },
        "notes": ["For actual browsing or page reading, switch back to web.open/search_query."],
    },
    {
        "id": "web.finance",
        "kind": "mcp",
        "use_when": "Current stock, fund, index, or crypto price lookup.",
        "call_shape": {
            "finance": [
                {
                    "ticker": "<symbol>",
                    "type": "equity|fund|index|crypto",
                    "market": "<ISO country or empty for crypto>",
                }
            ]
        },
        "notes": ["Prefer this over general search for quotes and market snapshots."],
    },
    {
        "id": "web.weather",
        "kind": "mcp",
        "use_when": "Current or forecast weather.",
        "call_shape": {
            "weather": [
                {
                    "location": "<country/area/city>",
                    "start": "<optional yyyy-mm-dd>",
                    "duration": "<optional days>",
                }
            ]
        },
        "notes": ["Prefer this over general search for weather forecasts."],
    },
    {
        "id": "web.sports",
        "kind": "mcp",
        "use_when": "Sports schedules, standings, and recent games.",
        "call_shape": {
            "sports": [
                {
                    "fn": "schedule|standings",
                    "league": "<supported league>",
                    "team": "<optional team alias>",
                }
            ]
        },
        "notes": ["Prefer this over general search for league schedules and standings."],
    },
    {
        "id": "browser_automation.execute",
        "kind": "sequence_protocol",
        "use_when": (
            "A page requires browser interaction, JavaScript rendering, or the search MCP "
            "cannot extract the needed content."
        ),
        "call_shape": {
            "protocol_id": "browser_automation.execute",
            "initial_context": {
                "url": "<target URL>",
                "task": "<what to read or inspect>",
            },
        },
        "notes": [
            "The browser protocol tries lightweight HTTP text fetch before Playwright.",
            "Use screenshots only as a last resort.",
        ],
    },
]


def _bool_from_kwargs(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _recommend(query: str, *, needs_images: bool, current_data_type: str) -> list[str]:
    if current_data_type in {"finance", "weather", "sports"}:
        return [f"web.{current_data_type}"]
    if needs_images:
        return ["web.image_query", "web.open"]
    if query:
        return ["web.search_query", "web.open", "web.find"]
    return ["web.search_query"]


def run(
    query: str = "",
    allow_fixed_fallback: bool = False,
    allow_mock_results: bool = False,
    needs_images: bool = False,
    current_data_type: str = "",
    **kwargs: Any,
) -> dict[str, Any]:
    """Return a machine-readable MCP table and LLM handoff prompt.

    The sequence runtime cannot execute external MCP tools directly yet. This
    node therefore exposes the routing table as prompt material and tells the
    model to call a real MCP tool next. The old DuckDuckGo script is only a
    deliberate fallback.
    """
    if not query:
        query = str(kwargs.get("search_query") or kwargs.get("q") or "").strip()
    allow_fixed_fallback = _bool_from_kwargs(allow_fixed_fallback)
    allow_mock_results = _bool_from_kwargs(allow_mock_results)
    needs_images = _bool_from_kwargs(needs_images)
    current_data_type = str(current_data_type or "").strip().lower()
    if current_data_type not in {"", "finance", "weather", "sports"}:
        current_data_type = ""

    route = "fixed_fallback" if allow_fixed_fallback else "mcp_prompt"
    recommended_tool_ids = _recommend(
        query,
        needs_images=needs_images,
        current_data_type=current_data_type,
    )
    prompt = (
        "搜索协议已经生成可用搜索工具分流表。请不要把本协议视为已经完成联网搜索；"
        "下一步应按 search_mcp_table 选择真实 MCP 工具调用。"
        "除非用户明确允许降级，固定 DuckDuckGo 脚本和 mock 结果不能替代真实来源。"
    )

    return {
        "success": True,
        "route": route,
        "query": query,
        "recommended_tool_ids": recommended_tool_ids,
        "search_mcp_table": SEARCH_MCP_TABLE,
        "llm_next_step_prompt": prompt,
        "fixed_fallback_allowed": allow_fixed_fallback,
        "mock_results_allowed": allow_mock_results,
    }


_card = {
    "kind": "script",
    "ref_id": "core/beichen_hub/sequence_protocol/general_search/search_mcp_router.py",
    "display_name": "Search MCP Router",
    "description": "Build a JSON routing table for real search MCP tools and LLM handoff.",
    "source": "general_search",
}
