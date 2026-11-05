"""Explicit fallback web search script for the General Search protocol."""

import random
from typing import Any, Dict, List

try:
    from duckduckgo_search import DDGS
    DDG_AVAILABLE = True
except ImportError:
    DDG_AVAILABLE = False


def search_with_duckduckgo(
    query: str,
    num_results: int = 10,
    region: str = "wt-wt",
    safesearch: str = "moderate",
) -> List[Dict[str, Any]]:
    """Search using DuckDuckGo API."""
    if not DDG_AVAILABLE:
        return []
    
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(
                query,
                region=region,
                safesearch=safesearch,
                max_results=num_results,
            ))
            return results
    except Exception:
        return []


def mock_search(query: str, num_results: int = 10) -> List[Dict[str, Any]]:
    """Mock search results for testing."""
    mock_titles = [
        f"About {query}: Introduction",
        f"{query} - Wikipedia",
        f"{query} - How it works",
        f"Understanding {query}",
        f"{query} - Best practices",
        f"The history of {query}",
        f"{query} in 2024",
        f"Everything about {query}",
        f"{query} simplified",
        f"Mastering {query}",
    ]
    mock_snippets = [
        f"This is a summary about {query}. It covers the basics and more.",
        f"{query} is an important concept in modern technology.",
        f"Learn everything you need to know about {query} in this article.",
        f"The complete guide to {query} from start to finish.",
        f"Discover the secrets of {query} with expert insights.",
    ]
    
    results = []
    for i in range(min(num_results, len(mock_titles))):
        results.append({
            "title": mock_titles[i],
            "href": f"https://example.com/{query.replace(' ', '_')}_{i}",
            "body": random.choice(mock_snippets),
        })
    return results


def run(
    query: str = "",
    num_results: int = 10,
    allow_mock_results: bool = False,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Entry point for the fallback script node."""
    # Try to get query from kwargs/context if not directly provided
    if not query:
        query = kwargs.get("query", "")
    
    # Add a default query just for testing if still nothing
    if not query:
        query = "general search example"
    
    results = search_with_duckduckgo(query, num_results=num_results)
    search_source = "duckduckgo" if results else "unavailable"
    is_mock = False
    warning = ""

    if not results and allow_mock_results:
        results = mock_search(query, num_results=num_results)
        search_source = "mock"
        is_mock = True
        warning = (
            "Mock results were explicitly allowed. They are test data and must "
            "not be treated as real search evidence."
        )
    elif not results:
        warning = (
            "DuckDuckGo fallback did not return results or is unavailable. "
            "Use a real search MCP instead of inventing results."
        )
    
    return {
        "success": bool(results),
        "query": query,
        "search_source": search_source,
        "is_mock": is_mock,
        "warning": warning,
        "result_count": len(results),
        "top_5": results[:5],
        "_full_results": results,
    }


# Protocol Interface Card definition
_card = {
    "kind": "script",
    "ref_id": "core/beichen_hub/sequence_protocol/general_search/fixed_web_search.py",
    "display_name": "Fixed Web Search Fallback",
    "description": "Optional DuckDuckGo fallback. Mock results require explicit permission.",
    "source": "general_search",
}
