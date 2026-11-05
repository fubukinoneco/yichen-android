"""Verified Android form defaults, not preset channels or inferred user intent.

Sources verified 2026-11-04:
OpenAI: https://developers.openai.com/api/reference/overview
DeepSeek: https://api-docs.deepseek.com/
Qwen: https://help.aliyun.com/zh/model-studio/base-url
GLM: https://docs.bigmodel.cn/cn/guide/develop/openai/introduction
Volcengine: https://docs.volcengine.com/docs/ark/base-url-and-authentication?lang=en
Ollama: https://docs.ollama.com/api/introduction

Volcengine /plan/v3 and /coding/v3 are separate billing/auth destinations, not
obsolete versions of the general endpoint. Ollama stays phone-local, not cloud.
Legacy saved addresses have no managed provenance and are never adopted.
"""
from __future__ import annotations

from urllib.parse import urlsplit


MANAGED_ENDPOINT_OPTION = "android_managed_endpoint"
ENDPOINT_DEFAULT_VERSION = 1
DEFAULT_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "glm": "https://open.bigmodel.cn/api/paas/v4",
    "volcengine": "https://ark.cn-beijing.volces.com/api/v3",
    "ollama": "http://localhost:11434/api",
}

# Future URL upgrades require both an exact historical default and an explicit,
# verified same-billing transition. A marker alone never authorizes redirection.
_KNOWN_ENDPOINT_DEFAULTS = {1: dict(DEFAULT_ENDPOINTS)}
_SAFE_ENDPOINT_UPGRADES = frozenset()


def endpoint_defaults_snapshot():
    return {"version": ENDPOINT_DEFAULT_VERSION, "providers": dict(DEFAULT_ENDPOINTS)}


def _known_marker(definition):
    options = definition.get("options")
    marker = options.get(MANAGED_ENDPOINT_OPTION) if isinstance(options, dict) else None
    if (not isinstance(marker, dict) or set(marker) != {"version", "adapter", "base_url"}
            or type(marker["version"]) is not int or marker["adapter"] != definition.get("adapter")
            or marker["base_url"] != definition.get("base_url")
            or _KNOWN_ENDPOINT_DEFAULTS.get(marker["version"], {}).get(marker["adapter"]) != marker["base_url"]):
        return None
    return marker


def endpoint_options_for_save(definition):
    """A changed/unknown URL cannot retain a stale automatic-default claim."""
    options = dict(definition.get("options", {}))
    if _known_marker(definition) is None:
        options.pop(MANAGED_ENDPOINT_OPTION, None)
    return options


def upgrade_managed_endpoint(definition):
    """Change only proven untouched managed URLs; all legacy URLs stay verbatim."""
    marker = _known_marker(definition)
    if (marker is None or marker["version"] == ENDPOINT_DEFAULT_VERSION
            or (marker["adapter"], marker["version"], ENDPOINT_DEFAULT_VERSION) not in _SAFE_ENDPOINT_UPGRADES):
        return definition
    endpoint = DEFAULT_ENDPOINTS.get(marker["adapter"])
    if endpoint is None:
        return definition
    # No local/credentialless route may become a remote authenticated route.
    if marker["adapter"] != "ollama" and definition.get("auth_kind") != "bearer":
        return definition
    if marker["adapter"] == "ollama" and urlsplit(endpoint).hostname not in {"localhost", "127.0.0.1", "::1"}:
        return definition
    options = dict(definition["options"])
    options[MANAGED_ENDPOINT_OPTION] = {"version": ENDPOINT_DEFAULT_VERSION,
        "adapter": marker["adapter"], "base_url": endpoint}
    return {**definition, "base_url": endpoint, "options": options}
