"""Android conversation expression is display guidance, never an execution grant."""
from __future__ import annotations

import re

from core.beichen_hub.capabilities.execution_evidence import ToolExecutionOriginKind
from core.beichen_hub.connectors.framework import FRAMEWORK_ADAPTER, FRAMEWORK_CONNECTOR_ID
from core.beichen_hub.contracts import ActorKind, CapabilityExposureMode, EventType, SessionScope
from core.beichen_hub.recovery.self_repair_policy import self_repair_event_activation
from mobile_reply_proof import native_conversation_event
from mobile_skill_contract import GUIDANCE_READER_ID


LOCAL = "native"
SHARED = "shared"
PURPOSE = "expression.conversation"
PROMPT_SOURCE = "runtime:android.conversation_expression.v1"
_APP_EXAMPLE = (
    '{"type":"app","runtime":"yc-app-1","title":"计数","preview":"按按钮增加当前计数。",'
    '"state":{"n":0},"controls":[{"type":"output","label":"次数","value":["var","n"]},'
    '{"type":"button","label":"增加","set":{"n":["add",["var","n"],1]}}]}'
)
_WEB_READER = "xsy_network_read_webpage"
_HEX32 = re.compile(r"[a-f0-9]{32}")
_HEX64 = re.compile(r"[a-f0-9]{64}")
_HOST_KEYS = {"owner_id", "principal_id", "workspace_id", "desktop_session_id", "desktop_worker_generation"}
_BINDING_KEYS = {"source_key", "authority_sha256", "input_sha256", "event_id"}


def _table(value):
    return value if isinstance(value, dict) else {}


def _host_scope(event):
    scope = _table(event.source.metadata.get("beichen_trusted_host_scope"))
    if (set(scope) != _HOST_KEYS or scope["desktop_session_id"] != event.session.session_id
            or type(scope["desktop_worker_generation"]) is not int or scope["desktop_worker_generation"] < 1
            or not all(isinstance(scope[key], str) and 0 < len(scope[key]) <= 256
                       and scope[key] == scope[key].strip() for key in ("owner_id", "principal_id", "workspace_id"))):
        return None
    return scope


def _conversation_event(event):
    return (event is not None and event.direct_user_interaction is True
        and event.source.metadata.get("reply_policy") == "should_reply"
        and event.source.metadata.get("context_policy") != "formal_input_only"
        and event.source.metadata.get("tool_policy") not in ("formal_no_tools", "formal_long_task")
        and not any(event.metadata.get(key) for key in ("beichen_agent_task_feedback", "trusted_internal_event"))
        and self_repair_event_activation(event) is None)


def _native(event):
    scope = _host_scope(event)
    connector_source = _table(event.source.metadata.get("source"))
    declared = _table(connector_source.get("metadata"))
    return (scope is not None and native_conversation_event(event, event.session.session_id)
        and event.actor.external_id == scope["principal_id"]
        and connector_source.get("platform") == "native" and connector_source.get("channel") == "native_web"
        and declared.get("workspace_id") == scope["workspace_id"]
        and event.reply_target.metadata.get("connector_id") == event.source.module_id
        and event.reply_target.address.get("actor_id") == scope["principal_id"]
        and event.reply_target.address.get("scope") == "direct")


def _shared(event):
    source, target, session = event.source, event.reply_target, event.session
    binding = _table(source.metadata.get("mobile_workspace"))
    if (target is None or source.adapter != FRAMEWORK_ADAPTER or source.module_id != FRAMEWORK_CONNECTOR_ID
            or session.thread_id is not None or session.scope not in (SessionScope.DIRECT, SessionScope.GROUP)
            or _host_scope(event) is None or set(binding) != _BINDING_KEYS
            or not all(isinstance(binding[key], str) and _HEX64.fullmatch(binding[key])
                       for key in ("source_key", "authority_sha256", "input_sha256"))
            or not isinstance(binding["event_id"], str) or not _HEX32.fullmatch(binding["event_id"])):
        return False
    from pydantic import ValidationError
    from mobile_workspace.contracts import digest
    from mobile_workspace.origin_contracts import FrameworkPdiFrozenRouteV2

    # The protected workspace adapter attaches this route after PDI admission;
    # the public text is never inspected for identity or transport claims.
    try:
        route = FrameworkPdiFrozenRouteV2.model_validate(source.metadata.get("mobile_workspace_route"))
    except ValidationError:
        return False
    accepted_key = digest([binding["source_key"], binding["event_id"]])
    address = target.address
    source_address = _table(source.metadata.get("source"))
    conversation_kind = session.scope.value
    return (event.event_id == "evt_" + accepted_key[:32] and source.external_event_id == accepted_key
        and source.instance_id == target.instance_id == route.workspace_id and target.adapter == FRAMEWORK_ADAPTER
        and target.metadata.get("connector_id") == FRAMEWORK_CONNECTOR_ID
        and route.actor_kind == "user" and event.actor.kind == ActorKind.USER
        and route.account_id == event.actor.external_id == address.get("account_id")
        and route.event_id == binding["event_id"] and route.conversation_kind == conversation_kind
        and address.get("workspace_id") == route.workspace_id and address.get("scope") == conversation_kind
        and route.conversation_id == address.get("conversation_id")
        and route.origin.kind == source_address.get("channel") == address.get("transport")
        and session.session_id == address.get("session_id")
            == f"framework:{route.workspace_id}:{conversation_kind}:{route.conversation_id}")


def surface_for(root, trigger, *, run_id=None, auxiliary_attention=False):
    if (auxiliary_attention or not _conversation_event(root) or not _conversation_event(trigger)
            or root.event_type != EventType.MESSAGE):
        return None
    if _native(root):
        if trigger == root:
            return LOCAL
        if (trigger.event_type == EventType.INTERACTION_RESPONSE and trigger.payload.run_id == run_id
                and trigger.actor == root.actor and trigger.session == root.session
                and trigger.reply_target == root.reply_target and _host_scope(trigger) == _host_scope(root)
                and _native(trigger)):
            return LOCAL
    elif trigger == root and _shared(root):
        return SHARED
    return None


def local_guide_context(context):
    root = getattr(context, "root_event", None)
    caller = getattr(context, "caller_binding", None)
    return (root is not None and caller is not None and caller.origin_kind == ToolExecutionOriginKind.MODEL
        and caller.run_id == context.run_id and caller.invocation_id == context.invocation_id
        and caller.source_adapter == root.source.adapter and caller.source_instance_id == root.source.instance_id
        and context.event_id == root.event_id and context.source == root.source and context.actor == root.actor
        and context.session == root.session and context.reply_target == root.reply_target
        and surface_for(root, root) == LOCAL)


def output_hint(surface, tools, definitions=()):
    if surface not in (LOCAL, SHARED):
        return ""
    common = (
        "Android reply presentation (optional): use ordinary Markdown and \\(...\\) or \\[...\\] for math. "
        "选最容易读的表达，和是否联网分开考虑。短答自然说清；多层讲解可分小标题，横向对照可用 Markdown 表。"
        "资料已足时，直接在终稿中排图文：每块顶层另起一行 ```yc1，下一行一个严格 JSON 对象，再单起一行 ``` 闭合。"
        "可连续放多块，换成实际数据，点明关键发现。常用写法："
        '比数量 {"type":"bar","values":[["label",12]]}，趋势 line、占比 pie 同结构；'
        '数据表 {"type":"table","columns":["项目","数量"],"rows":[["甲",12]]}；'
        '演变 {"type":"timeline","items":[["时间","事件"],["时间","转折"]]}；关系可用 flow/network。'
    )
    if surface == LOCAL:
        common += (
            "本机正文自带柱图点选和表格筛选（长按表格选「查看数据表」），按上例直接写即可。"
            "需要独立图片时可用制图工具。"
            "想在这条回复里点开即用，直接用一个 yc1 块交付临时小程序，写好正文就完成交付。"
            "由用户点开运行，关闭即重置。示例：" + _APP_EXAMPLE +
            "。按需求改状态、标签和按钮，运算可用 add/sub/mul/div。"
            "需要长期保留在工作区的独立页面，才适合组件创建和发布工具。"
            " Use inline media only for a verified "
            "image delivered in the same final reply."
        )
        if _WEB_READER in tools:
            common += " Cite only exact source_identity_ref values returned by a successful webpage read in this run."
    else:
        common += " Shared replies are data-only: no apps, embedded resources, private links, or source grants."
    guide = f'beichen_skill_read_guide with guide_id="yichen.framework.operating_guide" and purpose="{PURPOSE}"'
    if "beichen_skill_read_guide" in tools:
        common += f" For full schemas, call {guide}."
    elif "beichen_describe_capability" in tools and any(
            item.capability_id == GUIDANCE_READER_ID and item.enabled and item.llm_callable
            and item.exposure_mode == CapabilityExposureMode.DISCOVERABLE for item in definitions):
        common += (f' For full schemas, first use beichen_describe_capability(target_kind="tool", '
            f'name="{GUIDANCE_READER_ID}"); once supplied, call {guide}.')
    else:
        return common
    return common + f" 补查特殊结构可直读对应 purpose：图表用 {PURPOSE}.data，控件用 {PURPOSE}.widgets，已读格式可复用。"


GUIDE = r"""
正文优先用普通 Markdown；行内公式用 \(...\)，独立公式用 \[...\]，不用美元符号。图表、图解和数据小控件有助于理解时才加，不用每条都输出。

每块另起一行，顶层原样写三个反引号加 yc1，下一行一个严格 JSON 对象，再以单独一行三个反引号闭合。不要套进引用、列表、Markdown 代码示例或另一块内。可选 version=1 和 title；JSON 禁注释、单引号、尾逗号、重复键及非有限数；一块最多 16384 字符。实际数据、单位、结论要能在普通正文里核对。未闭合、畸形或未知类型原样降级。

```yc1
{"type":"bar","title":"示例：实测件数","unit":"件","values":[["甲",12],["乙",8]]}
```

以上只说明结构；以当前问题的实际数字、顺序、关系替换。缺失和估计要标明，不当成 0 或实测。按子目录读图表/图解或数据控件。共享渠道只发送 Markdown 与安全的声明式数据；源码作为普通代码示例，不加载外部资源、不转移本机授权。
"""

DATA_GUIDE = """
柱图、折线、饼图使用 values: [[类别, 数值], ...]，数组保留实际顺序。可选 unit、xLabel、yLabel；bar/pie 可在 colors 以类别名映射受支持的颜色名，例如 blue/green/orange；line/scatter 用 color。饼图只接收非负数据，至少一项大于 0，最多 12 类；筛选不重算原始占比。

```yc1
{"type":"scatter","title":"示例：面积与读数","xLabel":"面积","yLabel":"读数","points":[[1,2,"样本甲"],[3,4,"样本乙"]]}
```

```yc1
{"type":"table","columns":["项目","读数"],"rows":[["样本甲",2],["样本乙",4]]}
```

表格 rows 每行与 columns 等宽；缺值可用 null。table 自带数据表视图，本机可筛选；柱图和表格可在正文中各写一块。timeline 的 items 每项是 [日期或阶段, 标题, 可选说明]；columns 的 columns 是 2–4 项 [标题, 正文]。

```yc1
{"type":"flow","nodes":[["a","填写"],["b","核对"]],"edges":[["a","b","提交"]]}
```

network 与 flow 用同一结构（network 无方向）。节点 ID 唯一；边使用已声明 ID，可省略边标签。tree 的 nodes 是对象数组，节点为 {label, detail?, children?}。

```yc1
{"type":"function","title":"示例：平方","expression":["^","x",2],"domain":[-3,3]}
```

function 使用固定算术表达式树和变量 x，不是脚本；可选 range。drawing 用本地有限几何图元及可选位移，不用 SVG、URL 或外部图片：

```yc1
{"type":"drawing","size":[360,180],"duration":1800,"elements":[{"type":"circle","cx":60,"cy":90,"r":18,"fill":"blue","motion":{"translate":[240,0]}}]}
```
"""

WIDGET_GUIDE = """
以下是纯本地状态的声明式数据控件；不会发送消息、发起工具、保存到外部或共享点击状态。互联端按只读数据展示。

```yc1
{"type":"group","values":{"甲":3,"乙":5},"views":[{"type":"bar"},{"type":"table"}]}
```

group 以同一 values 对象供 bar、line、pie、table 等视图使用；各子视图不能重写 values。

```yc1
{"type":"sum","unit":"元","inputs":[["材料",12,0,30],["运费",8,0,20]],"target":20}
```

sum 输入每项 [名称, 初始值, 最小值, 最大值]；target 可选，不代表实际动作已执行。

```yc1
{"type":"quiz","question":"2 + 2","options":["3","4"],"answer":1,"explanation":"选项从 0 编号"}
```

quiz 的 answer 是可选的零基索引。experiment 的输入为 [变量, 标题, 初值, 最小值, 最大值, 步长]；视图用预定类型和有限表达式。例如：

```yc1
{"type":"experiment","inputs":[["row","行距",20,12,64,1]],"views":[{"type":"number","label":"增量","value":["add",["var","row"],3]},{"type":"dots","rows":4,"columns":5,"rowGap":["var","row"],"columnGap":52}]}
```
"""

_LOCAL_GUIDE = """

## 当前设备的正式本机终答

图片优先走实际的附件交付；只有同一条终答同时交付真实图片、且已取得它的精确附件 ID 时，才可在希望显示的位置放 {"type":"media","ref":"实际 att_ 附件 ID"} 的 yc1 块。不要把入站附件、本地路径、网络地址、其他会话或工具的临时产物当成交付图片，不要猜测标识。无法证实就保留正文或真正的附件卡。

聊天内临时小应用直接作为 yc1 正文交付，用 app、runtime 为 yc-app-1，提供 preview、非空 state、controls。工作区里长期保留的组件页是另一种交付。仅当前主聊天中已确认的终答由用户主动打开、运行。重开历史不会自动运行，快捷框和共享端不提供运行入口。状态仅属于当前实例，不读取手机、网络、文件、账号或原有会话；不自动执行或发送消息。下方示例只展示结构：

```yc1
""" + _APP_EXAMPLE + """
```

app 的其他控件有 slider（var/min/max/step）、checkbox（var）、choice（var/options）；字段必须匹配已声明变量类型。确实需要 HTML 时，type=html 使用 preview 和独立的 html 字符串；只用本地允许的安全呈现内容，无网络、外部依赖、权限请求、应用桥或导航。任一宿主不支持时只提供源码与正文说明，不能声称运行过。
"""

_CITATION_GUIDE = """
引用已成功读取的公开网页时，在相应事实后写 [[cite:<source_identity_ref>]]，把占位符替换为本 Run 成功读页工具回执中原样返回的完整 web-source: 指纹。搜索摘要、用户网址、旧会话、没有成功读到的内容或自造标识不产生引用。
"""


def local_guide_addendum(context):
    if not local_guide_context(context):
        return ""
    return _LOCAL_GUIDE + (_CITATION_GUIDE if any(
        tool.name == _WEB_READER for tool in context.catalog_snapshot.tools) else "")
