"""Plan ordinary channel reference edits without changing authority or storage."""
from __future__ import annotations

import copy
import re

from core.beichen_hub.identity_channels import (
    ChannelIdentityDetails, channel_identity_group_key, validate_channel_identity_groups,
)
from mobile_governance_identity import exact_account_key
from xingshi_contracts import XingshiInvalidRequest


def normalize_qq_account(domain, endpoint, account):
    if (domain == "external_channel"
            and (endpoint == "qq" or endpoint.startswith(("qq:", "onebot:")))):
        number = account.strip()
        if re.fullmatch(r"[0-9]+", number):
            return number.lstrip("0") or None
    return None


def plan_reference_channels(current, patches, *, allow_workspace_self=False, replace_nicknames=False):
    """Plan verified tuples; the owner checks uniqueness and applies the plan."""
    index = copy.deepcopy(current["channel_identity_index"]) if current else {}
    details = copy.deepcopy(current["channel_identities"]) if current else {}
    for patch in patches:
        domain, endpoint, account = (patch[key] for key in ("ingress_domain", "stable_endpoint", "channel_account_id"))
        workspace_endpoint = endpoint.casefold().startswith("yichen_framework:")
        workspace_self = (allow_workspace_self and domain == "external_channel"
            and endpoint.startswith("yichen_framework:") and re.fullmatch(r"[0-9a-f]{32}", account))
        if (domain.casefold() in {"yichen_native", "system_internal"}
                or endpoint.casefold() == "beichen-global" or (workspace_endpoint and not workspace_self)):
            raise XingshiInvalidRequest("xingshi.formal.native_binding_governance_only")
        qq = normalize_qq_account(domain, endpoint, account)
        if domain == "external_channel" and endpoint == "qq" and qq is None:
            raise XingshiInvalidRequest("xingshi.business.invalid_channel_reference")
        try:
            account = qq or account
            key = exact_account_key(domain, endpoint, account)
        except ValueError as error:
            raise XingshiInvalidRequest("xingshi.business.invalid_channel_reference") from error
        if patch["action"] == "remove":
            if key in index:
                index.pop(key)
                for group_key, group in list(details.items()):
                    group["account_ids"] = [item for item in group["account_ids"] if item["account_key"] != key]
                    if not group["account_ids"]:
                        del details[group_key]
            continue
        group_key = channel_identity_group_key(domain, endpoint)
        value = {"account_key": key, "account_id": account,
                 "ingress_domain": domain, "stable_endpoint": endpoint}
        for old_key, old_group in list(details.items()):
            if old_key != group_key:
                old_group["account_ids"] = [item for item in old_group["account_ids"] if item["account_key"] != key]
                if not old_group["account_ids"]:
                    del details[old_key]
        group = details.setdefault(group_key, {"account_ids": [], "nicknames": [], "attributes": {}})
        for offset, entry in enumerate(group["account_ids"]):
            if entry["account_key"] == key:
                group["account_ids"][offset] = value
                break
        else:
            group["account_ids"].append(value)
        index[key] = account
        if "nicknames" in patch:
            previous = () if replace_nicknames else group["nicknames"]
            group["nicknames"] = list(dict.fromkeys((*previous, *patch["nicknames"])))
        for name, values in patch.get("attributes", {}).items():
            group["attributes"][name] = list(dict.fromkeys((*group["attributes"].get(name, ()), *values)))
    try:
        parsed = {key: ChannelIdentityDetails.model_validate(group) for key, group in details.items()}
        validate_channel_identity_groups(parsed, index)
    except (TypeError, ValueError) as error:
        raise XingshiInvalidRequest("xingshi.business.invalid_channel_reference") from error
    return index, {key: group.model_dump(mode="json", exclude_none=True) for key, group in parsed.items()}
