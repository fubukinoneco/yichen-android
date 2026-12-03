"""Current search-tool guidance, not a query parser or provider selector."""

# Official Search syntax: https://api-docs.deepseek.com/zh-cn/guides/search/
DEEPSEEK_QUERY_GUIDANCE = (
    "仅已知当前调用所属的搜索配置为DeepSeek Search时，query最长128个Unicode字符（空格、引号和操作符也计数）。"
    "可在query中按需组合：site:example.org；多站site:a.org OR site:b.org；-site:example.org；"
    '-排除词；-"排除短语"；"精确短语"；lang:zh,en；'
    "after:2025或after:2025-01-01；before:2026或before:2026-06-01。"
    "query整串原样传给渠道，不拆词或改写操作符。当前渠道未知或不是DeepSeek时，不保证供应商专用语法生效。"
    "provider由当前调用所属的搜索配置决定，外部不得指定，不自动更换搜索引擎。"
)

BEICHEN_SEARCH_PROVIDER_DESCRIPTION = (
    "联网搜索，返回标题、链接和摘要，不自动读正文。只外发本次 query；搜索渠道由当前配置决定，不指定或切换。"
    "已知使用DeepSeek时，query最多128个Unicode字符；需要高级语法才用beichen_describe_capability精读本工具。"
    "限流或验证时停止重试并如实说明，不索要Key或伪造来源。"
)
