async function loadAutomation() {
  const board = v3View === "automation-free" ? "free" : "system";
  const system = board === "system";
  const page = { page: 1, pageSize: DEFAULT_PAGE_SIZE };
  let value = null,
    selectedId = null,
    dirty = false,
    formalSettings = null;
  const read = async ({ force = false } = {}) => {
    if (dirty && !force) throw new Error("当前有未保存修改，请先保存或放弃");
    const responses = await Promise.all([
      api(
        `/api/automation?board=${board}&page=${page.page}&page_size=${page.pageSize}`,
      ),
      system && embedded
        ? xingshiFormalHostRequest("settings_get", {}).catch(() => null)
        : Promise.resolve(null),
    ]);
    value = responses[0];
    formalSettings = responses[1];
    if (
      !value ||
      !Array.isArray(value.items) ||
      !Number.isSafeInteger(value.total)
    )
      throw new Error("自动任务分页读取合同无效");
    page.page = value.page;
    page.pageSize = value.page_size;
    render();
  };
  const render = () => {
    dirty = false;
    app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>${system ? "系统任务" : "自由计划"}</h2></div>${refreshToolbarMarkup()}</header>
      ${system ? renderXingshiAutomationControl(formalSettings) : renderFreePlanPolicy(value)}
      <section class="surface"><header class="sectionHeader"><h3>${system ? "注册任务" : "计划目录"}</h3></header><div class="sectionBody"><div class="tableScroll"><table class="v3Table"><thead>${system ? "<tr><th>任务</th><th>领域</th><th>时间</th><th>模式</th><th>状态</th><th></th></tr>" : "<tr><th>计划</th><th>时间</th><th>规划者</th><th>状态</th><th>下次执行</th><th></th></tr>"}</thead><tbody>${value.items.map((item) => (system ? systemTaskRow(item) : freePlanRow(item))).join("") || `<tr><td colspan="6">当前没有${system ? "系统任务" : "自由计划"}。</td></tr>`}</tbody></table></div><div id="automationPager"></div><div id="automationDetail"></div><div id="automationState" class="status"></div></div></section></div>`;
    renderPager(
      byId("automationPager"),
      page,
      value.total,
      (next) => {
        Object.assign(page, next);
        return read();
      },
      { label: system ? "系统任务" : "自由计划" },
    );
    app.querySelectorAll("[data-automation-detail]").forEach(
      (button) =>
        (button.onclick = () => {
          selectedId = button.dataset.automationDetail;
          renderAutomationDetail();
        }),
    );
    if (system) bindXingshiControl();
    else bindFreePolicy();
    createRefreshController({ refresh: read, hasDraft: () => dirty }).bind(app);
    mountV3PageFrame();
  };
  const renderAutomationDetail = () => {
    const item = value.items.find(
        (candidate) =>
          (candidate.task_id || candidate.schedule_id) === selectedId,
      ),
      host = byId("automationDetail");
    if (!item) {
      host.innerHTML = "";
      return;
    }
    if (board === "free") {
      host.innerHTML = `<section class="settingsFormGroup"><header><div><h3>${escapeHtml(item.name_zh || item.title || item.schedule_id)}</h3><p>${escapeHtml(item.schedule_id)}</p></div><button id="closeAutomationDetail" class="secondary">关闭</button></header><div class="v3DefinitionGrid">${[
        ["目标", item.goal],
        ["内容", item.content],
        ["时间规则", item.execution_time || item.trigger],
        ["补做", item.make_up_label || (item.make_up ? "是" : "否")],
        ["通知", freePlanNotification(item, true)],
        ["最近执行", item.last_result],
      ]
        .map(
          ([label, data]) =>
            `<div><span>${escapeHtml(label)}</span><pre>${escapeHtml(typeof data === "string" ? data : JSON.stringify(data ?? null, null, 2))}</pre></div>`,
        )
        .join(
          "",
        )}</div><div class="dialogActions"><button id="disableFreePlan" class="secondary">停用</button><button id="deleteFreePlan" class="danger">删除</button></div></section>`;
      byId("closeAutomationDetail").onclick = () => {
        selectedId = null;
        renderAutomationDetail();
      };
      byId("disableFreePlan").onclick = () => mutateFree("disable");
      byId("deleteFreePlan").onclick = () => mutateFree("delete");
      return;
    }
    const settings = item.editable_settings || {};
    host.innerHTML = `<section class="settingsFormGroup"><header><div><h3>${escapeHtml(item.display_name || item.name_zh || item.task_id)}</h3><p>${escapeHtml(item.task_id)}</p></div><button id="closeAutomationDetail" class="secondary">关闭</button></header>${
      Object.keys(settings).length
        ? `<div class="settingsFieldGrid">${Object.entries(settings)
            .map(([key, val]) =>
              typeof val === "boolean"
                ? `<label class="toggleOption"><input data-setting="${escapeHtml(key)}" type="checkbox" ${val ? "checked" : ""}>${escapeHtml(key)}</label>`
                : `<label class="settingsField"><span>${escapeHtml(key)}</span><input data-setting="${escapeHtml(key)}" value="${escapeHtml(val)}"></label>`,
            )
            .join(
              "",
            )}</div><div class="dialogActions"><button id="saveAutomationSettings">保存开放设置</button></div>`
        : '<div class="v3ReadonlyBlock"><strong>无开放设置</strong><span>该任务当前只提供状态和执行回执。</span></div>'
    }<div class="v3DefinitionGrid"><div><span>计划</span><pre>${escapeHtml(JSON.stringify(item.trigger || item.execution_time || null, null, 2))}</pre></div><div><span>健康</span><pre>${escapeHtml(JSON.stringify(item.health || null, null, 2))}</pre></div></div></section>`;
    byId("closeAutomationDetail").onclick = () => {
      selectedId = null;
      renderAutomationDetail();
    };
    host.querySelectorAll("[data-setting]").forEach(
      (input) =>
        (input.oninput = () => {
          dirty = true;
        }),
    );
    if (byId("saveAutomationSettings"))
      byId("saveAutomationSettings").onclick = () => saveSystemSettings(item);
  };
  const saveSystemSettings = async (item) => {
    const host = byId("automationDetail"),
      state = byId("automationState"),
      settings = {};
    host.querySelectorAll("[data-setting]").forEach((input) => {
      settings[input.dataset.setting] =
        input.type === "checkbox"
          ? input.checked
          : Number.isFinite(Number(input.value)) && input.value.trim() !== ""
            ? Number(input.value)
            : input.value;
    });
    let submitted = false;
    try {
      state.textContent = "正在保存并回读...";
      if (item.task_type === "xingshi_formal_task") {
        const before = await xingshiFormalHostRequest("settings_get", {});
        await xingshiFormalHostRequest("settings_update", {
          enabled: Boolean(before.enabled),
          timezone_name: String(settings.timezone_name || before.timezone_name),
          expected_revision: before.revision,
        });
        submitted = true;
        const after = await xingshiFormalHostRequest("settings_get", {});
        if (
          String(after.timezone_name) !==
            String(settings.timezone_name || before.timezone_name) ||
          Number(after.revision) <= Number(before.revision)
        )
          throw new Error("保存校验失败：星识任务设置未生效");
      } else {
        await api(
          "/api/automation/tasks",
          jsonBody({ task_id: item.task_id, settings }),
        );
        submitted = true;
      }
      await read({ force: true });
      const confirmed = value.items.find(
        (candidate) => candidate.task_id === item.task_id,
      );
      if (!confirmed) throw new Error("保存校验失败：当前页未回读到任务");
      if (
        Object.entries(settings).some(
          ([key, val]) =>
            JSON.stringify(confirmed.editable_settings?.[key]) !==
            JSON.stringify(val),
        )
      )
        throw new Error("保存校验失败：任务设置未按提交内容回读");
      byId("automationState").textContent = "已保存并回读确认";
    } catch (error) {
      const current = byId("automationState") || state;
      current.textContent =
        (submitted ? "设置已提交，但未能确认最新状态：" : "保存失败：") +
        (error.message || String(error));
    }
  };
  const mutateFree = async (action) => {
    const state = byId("automationState");
    if (
      !confirm(
        action === "delete"
          ? "确认删除计划？既有执行事实不会被抹除。"
          : "确认停用计划？",
      )
    )
      return;
    let submitted = false;
    try {
      const targetId = selectedId;
      await api(
        `/api/automation/free_plan/${action}`,
        jsonBody({ schedule_id: targetId }),
      );
      submitted = true;
      selectedId = null;
      await read();
      const still = value.items.find((item) => item.schedule_id === targetId);
      if (action === "delete" && still)
        throw new Error("删除校验失败：计划仍在当前页");
      if (action === "disable" && still && still.status !== "disabled")
        throw new Error("停用校验失败：计划状态未更新");
      byId("automationState").textContent =
        action === "delete" ? "计划已删除并回读" : "计划已停用并回读";
    } catch (error) {
      const current = byId("automationState") || state;
      current.textContent =
        (submitted ? "操作已提交，但未能确认最新状态：" : "操作失败：") +
        (error.message || String(error));
    }
  };
  const bindXingshiControl = () => {
    const input = byId("xingshiAutomationEnabled");
    if (!input) return;
    input.onchange = async () => {
      const state = byId("xingshiAutomationState");
      try {
        input.disabled = true;
        const before = await xingshiFormalHostRequest("settings_get", {});
        await xingshiFormalHostRequest("settings_update", {
          enabled: input.checked,
          timezone_name: before.timezone_name,
          expected_revision: before.revision,
        });
        const after = await xingshiFormalHostRequest("settings_get", {});
        if (
          after.enabled !== input.checked ||
          Number(after.revision) <= Number(before.revision)
        )
          throw new Error("保存校验失败：自动整理开关未生效");
        state.textContent = "已保存并回读确认";
      } catch (error) {
        input.checked = !input.checked;
        state.textContent = error.message || String(error);
      } finally {
        input.disabled = false;
      }
    };
  };
  const bindFreePolicy = () => {
    const input = byId("allowNonCorePlanRequests");
    if (!input) return;
    input.onchange = async () => {
      const desired = input.checked,
        state = byId("freePlanPolicyState");
      let submitted = false;
      try {
        input.disabled = true;
        await api(
          "/api/automation/free_plan/policy",
          jsonBody({ allow_non_core_admin_requests: desired }),
        );
        submitted = true;
        await read({ force: true });
        if (
          Boolean(
            value.free_plan_request_policy?.allow_non_core_admin_requests,
          ) !== desired
        )
          throw new Error("保存校验失败：计划门禁未生效");
        byId("freePlanPolicyState").textContent = "已保存并回读确认";
      } catch (error) {
        const currentInput = byId("allowNonCorePlanRequests");
        if (currentInput) currentInput.checked = !desired;
        const current = byId("freePlanPolicyState") || state;
        current.textContent =
          (submitted ? "设置已提交，但未能确认最新状态：" : "保存失败：") +
          (error.message || String(error));
      } finally {
        const currentInput = byId("allowNonCorePlanRequests");
        if (currentInput) currentInput.disabled = false;
      }
    };
  };
  await read();
}

const automationTime = (item) =>
  item.next_fire_at ||
  item.execution_time?.run_at ||
  item.trigger?.local_time ||
  item.trigger?.trigger_type ||
  "未声明";
const automationHealth = (item) =>
  item.health?.status || item.health?.phase || item.status || "未报告";
const freePlanNotification = (item, includePrompt = false) => {
  if (item.notify_beichen !== true) return "关闭";
  const prompt = String(item.notification_prompt || "").trim();
  return includePrompt && prompt ? `通知北辰\n${prompt}` : "通知北辰";
};
const systemTaskRow = (item) =>
  `<tr><td><strong>${escapeHtml(item.name_zh || item.display_name || item.task_id)}</strong><div class="mini">${escapeHtml(item.task_id)}</div></td><td>${escapeHtml(item.module_name || item.module_id || "-")}</td><td>${escapeHtml(automationTime(item))}</td><td>${escapeHtml(item.execution_mode_label || item.execution_mode || "-")}</td><td>${escapeHtml(automationHealth(item))}</td><td><button class="secondary" data-automation-detail="${escapeHtml(item.task_id)}">查看详情</button></td></tr>`;
const freePlanRow = (item) =>
  `<tr><td><strong>${escapeHtml(item.name_zh || item.title || item.schedule_id)}</strong><div class="mini">${escapeHtml(item.schedule_id)} · ${escapeHtml(freePlanNotification(item))}</div></td><td>${escapeHtml(automationTime(item))}</td><td>${escapeHtml(item.planner_display || item.planner?.display_name || item.planner || "北辰中枢")}</td><td>${escapeHtml(item.status || "-")}</td><td>${escapeHtml(item.next_fire_at || "-")}</td><td><button class="secondary" data-automation-detail="${escapeHtml(item.schedule_id)}">查看详情</button></td></tr>`;

function renderXingshiAutomationControl(settings) {
  return `<section class="surface"><header class="sectionHeader"><div><h3>星识云图自动整理</h3><p>关闭只停止尚未领取的定期整理，不影响获准的手动整理。</p></div><label class="toggleOption"><input id="xingshiAutomationEnabled" type="checkbox" ${settings?.enabled ? "checked" : ""} ${settings ? "" : "disabled"}>启用自动整理</label></header><div class="sectionBody"><div id="xingshiAutomationState" class="status">${settings ? "" : "桌面身份桥不可用，未读取开关状态"}</div></div></section>`;
}

function renderFreePlanPolicy(value) {
  const policy = value.free_plan_request_policy || {};
  return `<section class="surface"><header class="sectionHeader"><div><h3>计划请求门禁</h3><p>${escapeHtml(policy.prompt || "")}</p></div><label class="toggleOption"><input id="allowNonCorePlanRequests" type="checkbox" ${policy.allow_non_core_admin_requests ? "checked" : ""}>允许非核心管理员申请</label></header><div class="sectionBody"><div id="freePlanPolicyState" class="status"></div></div></section>`;
}
