---
protocol_id: general_search.search
protocol_name: 通用搜索
version: 0.1.0
description: >
  Provide a JSON routing table for real search MCP tools and guide the LLM to
  call the correct MCP next. Local DuckDuckGo search is an explicit fallback
  only and mock results are never treated as real search evidence.
disclosure: core
entry_node: start_policy
allow_normal_users: true
group_id: search
tags:
  - search
  - web
  - information
  - lookup
nodes:
  - node_id: start_policy
    node_type: policy
    title: 入口策略
    description: Extract the search intent, query, source constraints, and whether specialized current-data tools are better than general search.
    instruction: >
      Determine the search query and whether the request needs general web search,
      image search, finance, weather, sports, direct source opening, or browser automation.
  - node_id: search_mcp_router
    node_type: script
    title: 搜索 MCP 分流
    description: Return a JSON table of available search MCP choices and an LLM handoff prompt.
    interface_ref:
      kind: script
      ref_id: core/beichen_hub/sequence_protocol/general_search/search_mcp_router.py
    instruction: >
      Build the search_mcp_table prompt material. The next LLM step should call a
      real MCP tool from the table unless explicit fallback is allowed.
  - node_id: route_decision
    node_type: condition
    title: 路由判断
    description: Use real MCP handoff by default; use fixed fallback only when explicitly requested.
    instruction: Route to final_output when route=mcp_prompt; route to fixed_search_script only when route=fixed_fallback.
  - node_id: fixed_search_script
    node_type: script
    title: 固定网页搜索降级
    description: Optional fallback DuckDuckGo search. It is not the default path and mock results require explicit permission.
    interface_ref:
      kind: script
      ref_id: core/beichen_hub/sequence_protocol/general_search/fixed_web_search.py
    instruction: >
      Use only when allow_fixed_fallback=true. Never present mock results as real
      search results.
  - node_id: semantic_rank_script
    node_type: script
    title: 语义权重排序
    description: Deduplicate and rank fallback results when fallback search was used.
    interface_ref:
      kind: script
      ref_id: core/beichen_hub/sequence_protocol/general_search/semantic_weight_sort.py
    instruction: Deduplicate, sort, and summarize fallback search results.
  - node_id: final_output
    node_type: output
    title: 最终输出
    description: Return MCP routing prompt material, or fallback search output if fallback was explicitly selected.
    instruction: >
      If search_mcp_table is present, continue by calling the appropriate real MCP
      tool; do not treat the protocol output itself as final factual evidence.
bindings:
  - from_node: start_policy
    to_node: search_mcp_router
  - from_node: search_mcp_router
    to_node: route_decision
  - from_node: route_decision
    to_node: final_output
    label: mcp_prompt
    condition: The router produced MCP handoff prompt material.
    is_default: true
  - from_node: route_decision
    to_node: fixed_search_script
    label: fixed_fallback
    condition: The caller explicitly allowed fixed fallback search.
    is_default: false
  - from_node: fixed_search_script
    to_node: semantic_rank_script
  - from_node: semantic_rank_script
    to_node: final_output
when_to_use: >
  Use when a user asks to search the web, verify current information, find
  recent news, locate official sources, or decide which search/current-data MCP
  should be called next.
when_not_to_use: >
  Do not use when the answer is already available in the conversation context.
  Do not use for interactive pages that already require browser automation.
output_contract: >
  Default output contains route=mcp_prompt, recommended_tool_ids, search_mcp_table,
  and llm_next_step_prompt. Fallback output may contain sorted search summaries
  only when allow_fixed_fallback=true.
repair_notes: |
  If no external MCP is available, report that real search is unavailable instead of inventing results.
  Fixed DuckDuckGo fallback is best-effort only. Mock results require allow_mock_results=true and must be labeled as mock.
---

# 通用搜索能力协议

## 注册与渐进披露

注册摘要只暴露：本协议用于把搜索请求分流到真实 MCP 工具，并提供一个 JSON 表给 LLM 继续调用。协议正文被读取后，LLM 应知道：搜索协议本身不是搜索结果来源，它只是搜索工具选择器和提示材料生成器。

## 默认流程

```text
入口策略 -> 搜索 MCP 分流 -> 路由判断 -> 最终输出
```

默认路线返回 `search_mcp_table` 和 `llm_next_step_prompt`。LLM 读取后应继续调用真实 MCP，例如 `web.search_query`、`web.open`、`web.find`、`web.image_query`、`web.finance`、`web.weather` 或 `web.sports`。

## 降级路线

只有调用方明确传入 `allow_fixed_fallback=true` 时，协议才会走：

```text
搜索 MCP 分流 -> 路由判断 -> 固定网页搜索降级 -> 语义权重排序 -> 最终输出
```

固定搜索只是临时降级，不应替代真实 MCP。`mock_search` 仅供测试；除非同时传入 `allow_mock_results=true`，不能返回模拟搜索结果。

## 读取规则

- 用户要求搜索、验证最新消息、查官方来源时，可以使用本协议。
- 输出里的 `search_mcp_table` 是给 LLM 的工具选择提示，不是事实证据。
- 对需要准确引用的任务，搜索后必须打开原始来源阅读。
- 对金融、天气、体育类当前数据，应优先选择专用 MCP，而不是泛搜索。
- 对需要登录、交互、JavaScript 渲染或页面结构检查的任务，应转入浏览器协议。
