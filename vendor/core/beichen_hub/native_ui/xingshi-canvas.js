async function loadXingshiV2() {
  if (v3View === "xingshi-canvas") return loadXingshiFormalCanvas();
  return loadXingshiOverview();
}

function renderXingshiDesktopHostRequired(title) {
  app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>${escapeHtml(title)}</h2></div></header><section class="surface"><div class="sectionBody"><div class="xingshiDataUnavailable"><strong>需要易辰桌面</strong><div>请在已登录的易辰桌面中打开此页面。</div></div></div></section></div>`;
  mountV3PageFrame();
}

async function loadXingshiOverview() {
  if (!embedded || window.parent === window)
    return renderXingshiDesktopHostRequired("结构概览");
  const read = async () => {
    const [healthResult, settingsResult, scheduleResult] =
      await Promise.allSettled([
        xingshiFormalHostRequest("health", {}),
        xingshiFormalHostRequest("settings_get", {}),
        xingshiFormalHostRequest("organizer_schedule_status", {}),
      ]);
    const health =
      healthResult.status === "fulfilled" ? healthResult.value : {};
    const settings =
      settingsResult.status === "fulfilled" ? settingsResult.value : {};
    const schedule =
      scheduleResult.status === "fulfilled" ? scheduleResult.value : {};
    const tasks = schedule.task_statuses || [];
    const taskNames = {
      daily_event: "每日事件整理",
      daily_cognition_and_temporary_knowledge: "认知与临时知识",
      daily_relationship_and_organization: "人物与组织关系",
      weekly: "周记整理",
      monthly: "月记整理",
      yearly: "年记整理",
      monthly_backup: "每月备份",
    };
    const readiness = (value) =>
      value === true ? "就绪" : value === false ? "未就绪" : "未报告";
    const timestamp = (value) =>
      Number.isSafeInteger(value) && value > 0
        ? new Date(value).toLocaleString("zh-CN", { hour12: false })
        : "-";
    const backup = tasks.find((task) => task.task_kind === "monthly_backup");
    app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>结构概览</h2></div>${refreshToolbarMarkup()}</header>
      <section class="surface"><header class="sectionHeader"><h3>结构概述</h3><a href="${v3Href("xingshi-canvas")}">查看认知流程图</a></header><div class="sectionBody"><div class="summaryGrid">
        <div class="summaryItem"><span>正式运行</span><strong>${readiness(health.runtime_ready)}</strong></div><div class="summaryItem"><span>PostgreSQL</span><strong>${readiness(health.postgres_ready)}</strong></div><div class="summaryItem"><span>调度器</span><strong>${readiness(health.scheduler_alive)}</strong></div><div class="summaryItem"><span>自动整理</span><strong>${settings.enabled === true ? "开启" : settings.enabled === false ? "关闭" : "未报告"}</strong></div></div></div></section>
      <section class="surface"><header class="sectionHeader"><h3>认知链状态</h3></header><div class="sectionBody"><div class="tableScroll"><table class="v3Table"><thead><tr><th>认知链</th><th>上次完成</th><th>下次到期</th><th>状态</th><th>执行边界</th></tr></thead><tbody>${tasks.map((task) => `<tr><td><strong>${escapeHtml(taskNames[task.task_kind] || task.task_kind)}</strong></td><td>${timestamp(task.last_completed_cutoff_unix_ms)}</td><td>${timestamp(task.next_due_at_unix_ms)}</td><td>${task.missing_or_pending ? "待整理" : "已完成"}${task.pending_plan_count ? " · " + Number(task.pending_plan_count) + " 项待执行" : ""}</td><td>${task.requires_model ? "模型串行" : "确定性维护"}</td></tr>`).join("") || '<tr><td colspan="5">当前没有可验证的认知链状态。</td></tr>'}</tbody></table></div></div></section>
      <section class="surface"><header class="sectionHeader"><h3>备份状态</h3></header><div class="sectionBody"><div class="summaryGrid"><div class="summaryItem"><span>备份就绪</span><strong>${readiness(health.backup_ready)}</strong></div><div class="summaryItem"><span>最近备份截止时间</span><strong>${timestamp(backup?.last_completed_cutoff_unix_ms)}</strong></div><div class="summaryItem"><span>失败任务</span><strong>${escapeHtml(health.failed_runs ?? "未报告")}</strong></div><div class="summaryItem"><span>最近错误</span><strong>${escapeHtml(healthResult.status === "rejected" ? "状态读取失败" : health.last_error_code || "无")}</strong></div></div></div></section></div>`;
    createRefreshController({ refresh: read }).bind(app);
    mountV3PageFrame();
  };
  await read();
}

async function loadXingshiFormalCanvas() {
  if (!embedded || window.parent === window)
    return renderXingshiDesktopHostRequired("认知流程图");
  const graph = await xingshiFormalHostRequest("graph_read", {});
  if (
    !graph ||
    !["available", "unavailable"].includes(graph.state) ||
    !Array.isArray(graph.nodes) ||
    !Array.isArray(graph.edges)
  )
    throw new Error("星识认知流程图读取合同无效");
  if (graph.state === "unavailable") {
    app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>认知流程图</h2><p>当前发布图。</p></div>${refreshToolbarMarkup()}</header><section class="surface"><div class="sectionBody"><div class="xingshiDataUnavailable"><strong>认知流程图当前不可用</strong><div>${escapeHtml(graph.reason || "未发布认知流程图")}</div></div></div></section></div>`;
    createRefreshController({ refresh: loadXingshiFormalCanvas }).bind(app);
    mountV3PageFrame();
    return;
  }
  const normalized = graph.nodes.map((node) => ({
    ...node,
    x: Number(node.position?.x) || 0,
    y: Number(node.position?.y) || 0,
    width: Math.max(160, Number(node.size?.width) || 220),
    height: Math.max(72, Number(node.size?.height) || 96),
  }));
  const minX = Math.min(0, ...normalized.map((node) => node.x)),
    minY = Math.min(0, ...normalized.map((node) => node.y));
  const shiftX = 40 - minX,
    shiftY = 40 - minY;
  normalized.forEach((node) => {
    node.x += shiftX;
    node.y += shiftY;
  });
  const nodeById = new Map(normalized.map((node) => [node.node_id, node]));
  const canvasWidth = Math.max(
    960,
    ...normalized.map((node) => node.x + node.width + 80),
  );
  const canvasHeight = Math.max(
    620,
    ...normalized.map((node) => node.y + node.height + 80),
  );
  const edges = graph.edges.filter(
    (edge) => nodeById.has(edge.from_node) && nodeById.has(edge.to_node),
  );
  const edgeMarkup = edges
    .map((edge) => {
      const from = nodeById.get(edge.from_node),
        to = nodeById.get(edge.to_node);
      const x1 = from.x + from.width,
        y1 = from.y + from.height / 2,
        x2 = to.x,
        y2 = to.y + to.height / 2;
      return `<g><line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" marker-end="url(#xingshiArrow)"></line>${edge.label ? `<text x="${(x1 + x2) / 2}" y="${(y1 + y2) / 2 - 6}">${escapeHtml(edge.label)}</text>` : ""}</g>`;
    })
    .join("");
  const nodeMarkup = normalized
    .map(
      (node) =>
        `<button class="xingshiFormalNode ${node.runtime_ready ? "ready" : ""}" style="left:${node.x}px;top:${node.y}px;width:${node.width}px;min-height:${node.height}px" data-node-id="${escapeHtml(node.node_id)}"><strong>${escapeHtml(node.title || node.node_id)}</strong><span>${escapeHtml(node.node_type || node.step_kind || "-")}</span><small>${escapeHtml(node.description || "")}</small></button>`,
    )
    .join("");
  app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>认知流程图</h2><p>${escapeHtml(graph.title || graph.graph_id || "当前发布图")}</p></div>${refreshToolbarMarkup()}</header>
    <section class="surface"><header class="sectionHeader"><div class="summaryGrid"><div class="summaryItem"><span>发布时间</span><strong>${escapeHtml(graph.published_at || "-")}</strong></div><div class="summaryItem"><span>节点 / 连线</span><strong>${normalized.length} / ${edges.length}</strong></div><div class="summaryItem"><span>运行状态</span><strong>${graph.runtime_ready ? "就绪" : "未就绪"}</strong></div></div></header><div class="sectionBody"><div class="sequenceReadToolbar"><button id="xingshiZoomOut" class="secondary iconButton" title="缩小" aria-label="缩小">−</button><button id="xingshiZoomReset" class="secondary">100%</button><button id="xingshiZoomIn" class="secondary iconButton" title="放大" aria-label="放大">+</button></div><div class="xingshiFormalLayout"><div id="xingshiFormalViewport" class="xingshiFormalViewport"><div id="xingshiFormalCanvas" class="xingshiFormalCanvas" style="width:${canvasWidth}px;height:${canvasHeight}px"><svg width="${canvasWidth}" height="${canvasHeight}" aria-hidden="true"><defs><marker id="xingshiArrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 Z"></path></marker></defs>${edgeMarkup}</svg>${nodeMarkup}</div></div><aside id="xingshiNodeDetail" class="sequenceDocument"><strong>节点详情</strong><p>选择节点查看执行信息。</p></aside></div></div></section></div>`;
  const viewport = byId("xingshiFormalViewport"),
    canvas = byId("xingshiFormalCanvas"),
    detail = byId("xingshiNodeDetail");
  let scale = 1,
    panX = 0,
    panY = 0,
    drag = null;
  const transform = () => {
    canvas.style.transform = `translate(${panX}px,${panY}px) scale(${scale})`;
    byId("xingshiZoomReset").textContent = Math.round(scale * 100) + "%";
  };
  const setScale = (next) => {
    scale = Math.min(1.8, Math.max(0.45, next));
    transform();
  };
  byId("xingshiZoomOut").onclick = () => setScale(scale - 0.1);
  byId("xingshiZoomIn").onclick = () => setScale(scale + 0.1);
  byId("xingshiZoomReset").onclick = () => {
    scale = 1;
    panX = 0;
    panY = 0;
    transform();
  };
  viewport.onpointerdown = (event) => {
    if (event.target.closest(".xingshiFormalNode")) return;
    drag = { x: event.clientX - panX, y: event.clientY - panY };
    viewport.setPointerCapture(event.pointerId);
  };
  viewport.onpointermove = (event) => {
    if (!drag) return;
    panX = event.clientX - drag.x;
    panY = event.clientY - drag.y;
    transform();
  };
  viewport.onpointerup = viewport.onpointercancel = () => {
    drag = null;
  };
  viewport.onwheel = (event) => {
    event.preventDefault();
    setScale(scale + (event.deltaY < 0 ? 0.08 : -0.08));
  };
  canvas.querySelectorAll(".xingshiFormalNode").forEach(
    (button) =>
      (button.onclick = () => {
        const node = nodeById.get(button.dataset.nodeId);
        if (!node) return;
        detail.innerHTML = `<strong>${escapeHtml(node.title || node.node_id)}</strong><dl><dt>节点 ID</dt><dd>${escapeHtml(node.node_id)}</dd><dt>类型</dt><dd>${escapeHtml(node.node_type || "-")}</dd><dt>步骤</dt><dd>${escapeHtml(node.step_kind || "-")}</dd><dt>执行器</dt><dd>${escapeHtml(node.executor || "-")}</dd><dt>操作</dt><dd>${escapeHtml(node.operation || "-")}</dd><dt>运行状态</dt><dd>${node.runtime_ready ? "就绪" : "未就绪"}</dd></dl><p>${escapeHtml(node.description || "")}</p>`;
      }),
  );
  createRefreshController({ refresh: loadXingshiFormalCanvas }).bind(app);
  mountV3PageFrame();
}
