"""Schema-free navigation over the actual visible, executable Android catalog."""
from dataclasses import replace
from core.beichen_hub.capabilities.labels import capability_display_name
from mobile_business_guidance import capability_operation_guide, package_operation_guide
from core.beichen_hub.contracts import CapabilityExposureMode
from core.beichen_hub.errors import HUB_CAPABILITY_UNKNOWN, HubRuntimeError


_EXACT_DESCRIPTION_GUIDE = (
    "本轮 tools 已有的工具直接调用。已知确切 ID 或工具名但尚未披露时，直接用 "
    "beichen_describe_capability(name=原名,target_kind=tool)，不重复搜索或列包。"
    "目录和定义均不授予业务权限；以本轮实际 tools 和原执行权限为准。"
)


def _card(item):
    return {"target_kind": "tool", "target_id": item.capability_id,
        "capability_id": item.capability_id, "llm_name": item.llm_name,
        "display_name": capability_display_name(item), "description": item.description[:512],
        "behavior_path": list(item.behavior_path), "side_effect": item.side_effect.value,
        "directly_available": item.foundational, "guide": capability_operation_guide(item.capability_id)}


def _page(items, cursor, limit):
    end = cursor + limit
    return items[cursor:end], {"total": len(items), "truncated": end < len(items),
        "next_cursor": end if end < len(items) else None}


class _Navigation:
    def __init__(self, original, explore, directory=None):
        self.original, self.explore, self.directory = original, explore, directory

    def execute(self, arguments, context):
        snapshot = context.catalog_snapshot
        limit, cursor = arguments.get("limit", 50 if self.explore else 20), arguments.get("cursor", 0)
        if type(limit) is not int or not 1 <= limit <= 50 or type(cursor) is not int or cursor < 0:
            raise ValueError("mobile.tools.navigation.arguments_invalid")
        visible = [i for i in snapshot.capabilities if i.exposure_mode == CapabilityExposureMode.DISCOVERABLE]
        directory = self.directory() if callable(self.directory) else self.directory
        if directory is not None:
            projection = directory.project(snapshot)
            packages, tools = projection["packages"], projection["tools"]
            revision = projection["revision"]
        else:
            packages = [{**item.model_dump(mode="json"), "order": 0} for item in snapshot.packages]
            tools = [{**_card(item), "package_id": item.package_id, "order": 0} for item in visible]
            revision = 0
        if self.explore:
            requested = arguments.get("package_id")
            package = next((item for item in packages if item["package_id"] == requested), None)
            if requested is not None and package is None:
                raise HubRuntimeError(HUB_CAPABILITY_UNKNOWN, f"Unknown capability package: {requested}")
            result = ({key: package[key] for key in ("package_id", "display_name", "description", "parent_package_id")}
                if package is not None else {})
            if package is not None:
                result["guide"] = package_operation_guide(requested)
            entries = [{"kind": "package", **item, "guide": package_operation_guide(item["package_id"])}
                for item in packages if item["parent_package_id"] == requested]
            entries += [{"kind": "tool", **item} for item in tools if item["package_id"] == requested]
            entries.sort(key=lambda item: (item["order"], item["kind"],
                item["package_id"] if item["kind"] == "package" else item["capability_id"]))
            selected, paging = _page(entries, cursor, limit)
            result.update(paging)
            result["directory_revision"] = revision
            result["packages"] = [i for i in selected if i["kind"] == "package"]
            result["tools" if requested else "direct_tools"] = [i for i in selected if i["kind"] == "tool"]
            return result
        query = arguments.get("query", "").strip().casefold()
        if not query:
            result = self.original.execute(arguments, context)
            roots = [{"target_kind": "behavior_node", "target_id": item["package_id"],
                "display_name": item["display_name"], "description": item["description"], "order": item["order"],
                "guide": package_operation_guide(item["package_id"])} for item in packages if item["parent_package_id"] is None]
            roots += [item for item in tools if item["package_id"] is None]
            roots.sort(key=lambda item: (item["order"], item["target_id"]))
            result["cards"], paging = _page(roots, cursor, limit)
            return {**result, **paging, "directory_revision": revision}
        packages = {item["package_id"]: item for item in packages}
        matches = []
        for item in tools:
            path, package_id, seen = [], item["package_id"], set()
            while package_id in packages and package_id not in seen:
                seen.add(package_id)
                package = packages[package_id]
                path.extend((package["display_name"], package["description"]))
                package_id = package["parent_package_id"]
            haystack = " ".join((item["capability_id"], item["llm_name"], item["description"],
                item["display_name"], *item["behavior_path"], *path)).casefold()
            score = 3 if query in haystack else sum(token in haystack for token in query.split())
            if score: matches.append((-score, item["order"], item["capability_id"], item))
        # Preserve the original service's eligibility rules for protocol cards.
        for card in self.original.execute({"query": query, "limit": 8}, context)["cards"]:
            if card["target_kind"] != "tool": matches.append((-3, 0, card["target_id"], card))
        matches.sort(key=lambda item: item[:3])
        cards, paging = _page([i[3] for i in matches], cursor, limit)
        return {"cards": cards, **paging, "directory_revision": revision}


class _DescribeOperationGuide:
    def __init__(self, delegate):
        self.delegate = delegate

    def execute(self, arguments, context):
        result = self.delegate.execute(arguments, context)
        if isinstance(result, dict) and result.get("target_kind") == "tool":
            return {**result, "operation_guide": capability_operation_guide(result["target_id"])}
        return result


def wrap_navigation_registration(registration, *, directory=None):
    name = registration.definition.capability_id
    if name == "beichen.describe_capability":
        return replace(registration, definition=registration.definition.model_copy(update={
            "description": registration.definition.description + _EXACT_DESCRIPTION_GUIDE
            + "只复用当前运行和逻辑工作线程仍有效的回执；模式、目录版本和有效期由原宿主核验。"
            "纯目录重排、展开其他目录不会自动关闭已披露工具。"}),
            handler=_DescribeOperationGuide(registration.handler))
    if name not in {"beichen.list_capabilities", "beichen.explore.package"}: return registration
    schema = registration.definition.input_schema
    properties = {**schema["properties"], "cursor": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50}}
    description = (
        ("搜索实际可见的工具与序轨能力，返回 target_kind 区分两者；不是优先搜索能力。" if name == "beichen.list_capabilities"
         else "展开一个精确工具包节点；package_id 使用目录中的规范 ID，不使用中文显示名。")
        + " 默认搜索20项、展开50项，limit最多50；cursor从0起，返回next_cursor则继续，不能把第一页当全目录。"
        + _EXACT_DESCRIPTION_GUIDE
        + " 正式记忆分支用 xingshi_query 定位、xingshi_get_record 精读；维护分支的 xingshi_mutate_business 按原权限写入。"
        "写TXT并发送直接create_text→deliver_file。"
        " 文字/Office附件找android_documents，联网搜索找xsy_network_search，手机操作找android_device。")
    output_schema = registration.definition.output_schema
    if name == "beichen.list_capabilities":
        output_schema = {**output_schema, "properties": {
            **output_schema["properties"],
            "cards": {**output_schema["properties"]["cards"], "maxItems": 50},
            "total": {"type": "integer", "minimum": 0},
            "next_cursor": {"type": ["integer", "null"], "minimum": 0},
            "directory_revision": {"type": "integer", "minimum": 0},
        }, "required": ["cards", "truncated", "total", "next_cursor"]}
    return replace(registration, definition=registration.definition.model_copy(update={
        "description": description, "input_schema": {**schema, "properties": properties},
        "output_schema": output_schema}),
        handler=_Navigation(registration.handler, name == "beichen.explore.package", directory))
