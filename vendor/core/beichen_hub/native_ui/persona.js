async function loadModule01RuntimeSettings(host = app, isCurrent = () => true) {
  let value = await api("/api/module01/settings");
  if (!isCurrent()) return;
  const render = () => {
    const model = value.personality_model || {},
      context = value.context_limits || {};
    const soft = value.soft_budget || {},
      emergency = value.emergency_boundaries || {};
    const binding = model.binding || {},
      routes = model.routes || [];
    const dimensions = [
      "model_invocations",
      "model_input_tokens",
      "model_output_tokens",
      "tool_calls",
      "tool_active_milliseconds",
      "active_milliseconds",
      "retries",
      "proactive_contacts",
    ];
    const routeOptions = routes
      .map(
        (route) =>
          `<option value="${escapeHtml(routeValue(route))}" ${
            route.channel_id === binding.channel_id &&
            route.model_id === binding.model_id
              ? "selected"
              : ""
          } ${
            route.credential_ready === false ? "disabled" : ""
          }>${escapeHtml(route.channel_id + " / " + route.model_id)}${
            route.selectable ? "" : " · 保存时启用"
          }</option>`,
      )
      .join("");
    const budgetRows = dimensions
      .map(
        (key) => `<tr><td>${escapeHtml(key)}</td>
      <td><input id="initial_${escapeHtml(key)}" type="number" min="0" step="1" value="${escapeHtml((soft.initial || {})[key] ?? 0)}"></td>
      <td><input id="renewal_${escapeHtml(key)}" type="number" min="0" step="1" value="${escapeHtml((soft.renewal || {})[key] ?? 0)}"></td>
      <td><input id="hard_${escapeHtml(key)}" type="number" min="0" step="1" placeholder="未设置" value="${escapeHtml((emergency.default_hard_limits || {})[key] ?? "")}"></td></tr>`,
      )
      .join("");
    host.innerHTML = `<div class="hubSettingsForm"><header class="settingsPageHeader"><div><h2>运行设置</h2>
      <p>人格模型和运行策略分别使用 revision 控制。</p></div></header>
      <section class="settingsFormGroup"><header><div><h3>唯一人格模型</h3><p>渠道或 QQ 不再选择北辰的对话模型。</p></div></header>
        <div class="settingsFieldGrid"><label class="settingsField"><span>人格对话模型</span><select id="module01Model">${routeOptions}</select></label>
        <label class="settingsField"><span>逻辑 Run 并发</span><input id="module01Concurrency" type="number" value="1" readonly disabled><small>因逻辑问题暂时关闭；当前固定为 1。</small></label></div>
        <div class="runtimeMetricGrid"><div class="runtimeMetric"><span>并发状态</span><strong>暂时关闭</strong></div>
          <div class="runtimeMetric"><span>渠道硬限制</span><strong>${escapeHtml(model.channel_hard_limit ?? "-")}</strong></div>
          <div class="runtimeMetric"><span>最终生效</span><strong>${escapeHtml(model.effective_concurrency ?? 1)}</strong></div></div>
        <p class="mini">逻辑 Run 并发固定为 1 · generation ${escapeHtml(
          model.generation ?? "-",
        )} · revision ${escapeHtml(model.revision ?? 0)}</p>
        <footer class="settingsSaveBar"><button id="saveModule01Model">保存人格模型</button><div id="module01ModelState" class="status"></div></footer></section>
      <section class="settingsFormGroup"><header><div><h3>上下文上限</h3><p>AgentConfig 有效值。</p></div></header>
        <div class="settingsFieldGrid">
          <label class="settingsField"><span>总 token 上限</span><input id="runtimeMaxContext" type="number" min="2048" step="1" value="${escapeHtml(context.max_context_tokens ?? "")}"></label>
          <label class="settingsField"><span>输出预留 token</span><input id="runtimeReservedOutput" type="number" min="256" step="1" value="${escapeHtml(context.reserved_output_tokens ?? "")}"></label>
          <label class="settingsField"><span>转录最大字节数</span><input id="runtimeTranscriptBytes" type="number" min="1024" step="1" value="${escapeHtml(context.max_transcript_bytes ?? "")}"></label>
          <label class="settingsField"><span>压缩目标比例</span><input id="runtimeCompactionRatio" type="number" min="0.251" max="0.999" step="0.01" value="${escapeHtml(context.compaction_target_ratio ?? "")}"></label>
        </div><p class="mini">最大输入 ${escapeHtml(context.max_input_tokens ?? "-")} token</p></section>
      <section class="settingsFormGroup"><header><div><h3>软预算与续批</h3><p>初始授权、续批幅度与紧急硬边界分开显示。</p></div></header>
        <div class="tableScroll"><table class="budgetTable"><thead><tr><th>维度</th><th>初始软预算</th><th>续批幅度</th><th>默认硬边界</th></tr></thead>
        <tbody>${budgetRows}</tbody></table></div>
        <label class="settingsField"><span>无进展复核窗口</span><input id="runtimeNoProgressWindows" type="number" min="1" step="1" value="${escapeHtml(soft.no_progress_review_windows ?? "")}"></label></section>
      <section class="settingsFormGroup"><header><div><h3>紧急硬边界</h3><p>运行熔断与等待复核边界。</p></div></header>
        <div class="settingsFieldGrid">
          <label class="settingsField"><span>单次运行最长秒数</span><input id="runtimeMaxActive" type="number" min="0.001" step="1" value="${escapeHtml(emergency.max_active_seconds ?? "")}"></label>
          <label class="settingsField"><span>交互等待秒数</span><input id="runtimeInteractionTimeout" type="number" min="0.001" step="1" value="${escapeHtml(emergency.interaction_timeout_seconds ?? "")}"></label>
          <label class="settingsField"><span>连续工具失败批次</span><input id="runtimeFailedBatches" type="number" min="1" step="1" value="${escapeHtml(emergency.max_consecutive_failed_tool_batches ?? "")}"></label>
          <label class="settingsField"><span>崩溃熔断次数</span><input id="runtimeCrashFuse" type="number" min="1" step="1" value="${escapeHtml(emergency.crash_loop_fuse_count ?? "")}"></label>
          <label class="settingsField"><span>默认等待复核毫秒</span><input id="runtimeWaitReview" type="number" min="1000" step="1" placeholder="不自动复核" value="${escapeHtml(emergency.default_wait_review_milliseconds ?? "")}"></label>
        </div></section>
      <div class="readonlyNotice">策略 revision ${escapeHtml(value.revision ?? 0)} · Agent 下一安全边界生效 · 责任预算仅影响之后的新授权与续批；既有账户和预留预算不追溯修改。</div>
      <footer class="settingsSaveBar"><button id="saveModule01Runtime">保存运行策略</button><div id="module01RuntimeState" class="status"></div></footer></div>`;
    byId("saveModule01Model").onclick = async () => {
      const button = byId("saveModule01Model"),
        stateHost = byId("module01ModelState");
      try {
        const selected = parseRouteValue(byId("module01Model").value);
        const concurrency = 1;
        button.disabled = true;
        stateHost.textContent = "正在读取人格模型最新状态...";
        const previous = value.personality_model || {};
        const refreshed = await api("/api/module01/settings");
        if (!isCurrent()) return;
        value.personality_model = refreshed.personality_model;
        const expected_revision = personalityModelSaveRevision(
          value.personality_model || {},
          previous,
        );
        stateHost.textContent = "正在通过人格模型服务保存...";
        const result = await api(
          "/api/module01/settings",
          jsonBody({
            action: "update_personality_runtime",
            expected_revision,
            personality_model: {
              channel_id: selected[0],
              model_id: selected[1],
              user_max_concurrency: concurrency,
            },
          }),
        );
        if (!isCurrent()) return;
        value = result.settings;
        render();
        byId("module01ModelState").textContent =
          "已保存 · receipt " + result.receipt.receipt_id;
      } catch (error) {
        if (isCurrent()) stateHost.textContent = error.message;
      } finally {
        if (isCurrent() && button.isConnected) button.disabled = false;
      }
    };
    byId("saveModule01Runtime").onclick = async () => {
      const button = byId("saveModule01Runtime"),
        stateHost = byId("module01RuntimeState");
      const integer = (id) => {
        const result = Number(byId(id).value);
        if (!Number.isInteger(result))
          throw new Error("预算与计数边界必须为整数");
        return result;
      };
      try {
        const initial = {},
          renewal = {},
          hard = {};
        dimensions.forEach((key) => {
          initial[key] = integer("initial_" + key);
          renewal[key] = integer("renewal_" + key);
          const raw = byId("hard_" + key).value.trim();
          if (raw !== "") hard[key] = integer("hard_" + key);
        });
        const waitRaw = byId("runtimeWaitReview").value.trim();
        button.disabled = true;
        stateHost.textContent = "正在保存运行策略...";
        const result = await api(
          "/api/module01/settings",
          jsonBody({
            action: "update_runtime_policy",
            expected_revision: Number(value.revision ?? 0),
            context_limits: {
              max_context_tokens: integer("runtimeMaxContext"),
              reserved_output_tokens: integer("runtimeReservedOutput"),
              max_transcript_bytes: integer("runtimeTranscriptBytes"),
              compaction_target_ratio: Number(
                byId("runtimeCompactionRatio").value,
              ),
            },
            soft_budget: {
              initial,
              renewal,
              no_progress_review_windows: integer("runtimeNoProgressWindows"),
            },
            emergency_boundaries: {
              max_active_seconds: Number(byId("runtimeMaxActive").value),
              interaction_timeout_seconds: Number(
                byId("runtimeInteractionTimeout").value,
              ),
              max_consecutive_failed_tool_batches: integer(
                "runtimeFailedBatches",
              ),
              crash_loop_fuse_count: integer("runtimeCrashFuse"),
              default_hard_limits: hard,
              default_wait_review_milliseconds:
                waitRaw === "" ? null : integer("runtimeWaitReview"),
            },
          }),
        );
        if (!isCurrent()) return;
        value = result.settings;
        render();
        byId("module01RuntimeState").textContent =
          "已保存 revision " + result.receipt.actual_revision;
      } catch (error) {
        if (isCurrent()) stateHost.textContent = error.message;
      } finally {
        if (isCurrent() && button.isConnected) button.disabled = false;
      }
    };
  };
  render();
}
async function loadHub(host = app, isCurrent = () => true) {
  const isBasicPersonaRevision = (revision) =>
    typeof revision === "string" && revision.length === 64 && /^[0-9a-f]{64}$/.test(revision);
  let value = await api("/api/hub/settings?include_prompt_preview=false");
  if (!isCurrent()) return;
  const persona = value.persona;
  const appearance = value.appearance || {};
  const avatarDataUrl = appearance.avatar_data_url || null;
  host.innerHTML = `<div class="hubSettingsForm basicPersonaForm"><header class="settingsPageHeader"><div><h2>基础人格</h2>
    </div></header>
    <section class="settingsFormGroup hubIdentityCard">
      <img id="avatarPreview" class="hubIdentityAvatar" alt="AI 头像预览" ${
        avatarDataUrl ? `src="${escapeHtml(avatarDataUrl)}"` : ""
      }>
      <div class="hubIdentityFields">
        <div><h3>AI 形象与名称</h3></div>
        <label class="settingsField"><span>AI 名称</span><input id="aiName" maxlength="32" value="${escapeHtml(
          appearance.ai_name || "北辰中枢",
        )}"><small>用于对话中的称呼；主人格保留 <code>&#123;&#123;ASSISTANT_NAME&#125;&#125;</code> 时，只在实际提示词渲染时替换，保存原文不变。</small></label>
        <div class="hubIdentityActions">
          <label class="filePick"><input id="avatarFile" type="file" accept="image/png,image/jpeg,image/webp,image/gif"><span>更换头像</span></label>
          <button id="clearAvatar" class="secondary" type="button">清除头像</button>
        </div>
      </div>
    </section>
    <section class="settingsFormGroup"><header><h3>主人格提示词</h3></header>
      <textarea id="personality" aria-label="主人格提示词" class="settingsLargeText" maxlength="32768">${escapeHtml(persona.personality || "")}</textarea></section>
    <section class="settingsFormGroup"><header><h3>工作状态</h3><button id="addMode" class="secondary" type="button">新增工作状态</button></header>
      <label class="settingsField"><span>当前工作状态</span><select id="activeWorkModeTarget" disabled></select><small id="activeWorkModeState" role="status">正在读取当前工作状态...</small></label>
      <div id="workModes" class="workModeTable"></div></section>
    <section id="personaPromptDisplay" class="settingsFormGroup personaPromptDisplay">
      <header><h3>人格提示词展示</h3><button id="refreshPersonaPrompt" class="secondary" type="button" title="刷新提示词" aria-label="刷新提示词">&#8635;</button></header>
      <div class="settingsFieldGrid"><label class="settingsField"><span>来源</span><select id="promptSource"><option value="configuration">当前配置投影</option><option value="latest">最近实际调用</option></select></label>
      <label class="settingsField"><span>工作状态</span><select id="promptWorkMode"></select></label></div>
      <p id="promptMetadata" class="muted" role="status"></p>
      <textarea id="personaPromptContent" aria-label="人格提示词展示" class="settingsLargeText" readonly></textarea>
      <div id="promptTokenInfo" class="summaryGrid"></div></section>
    <footer class="settingsSaveBar"><button id="saveBasicPersona" type="button">保存基础人格</button><div id="state" class="status" role="status"></div></footer><div id="personaSaveHost"></div></div>`;
  const workModes = byId("workModes");
  const modeRow = (item, isNew = false) =>
    `<div class="workModeRow"><input aria-label="工作状态 ID" class="modeId" type="number" min="1" max="65535" ${isNew ? "" : "readonly"} value="${escapeHtml(
      item.mode_id,
    )}"><input aria-label="工作状态名称" class="modeTitle" maxlength="128" value="${escapeHtml(
      item.title,
    )}"><textarea aria-label="工作状态提示词" class="modePrompt" maxlength="32768">${escapeHtml(
      item.prompt || "",
    )}</textarea></div>`;
  workModes.innerHTML =
    '<div class="workModeHeader"><span>ID</span><span>名称</span><span>工作状态提示词</span></div>' +
    (persona.work_modes || []).map((item) => modeRow(item)).join("");
  const pendingCandidates = new Map();
  const fieldError = (field, message) => {
    field?.setAttribute("aria-invalid", "true");
    field?.focus();
    throw new Error(message);
  };
  const explainError = (error) => {
    const code = String(error.message || error);
    if (/base_revision_mismatch/.test(code))
      return "当前配置已被其他操作修改，本次未保存。草稿保留，请核对后重新编辑，不会自动覆盖最新配置。";
    if (/context_scope_mismatch/.test(code)) return "当前会话范围已变化，本次未保存。";
    if (/password_invalid|credential_invalid|password_verification_failed|governance_credential.authentication_failed/.test(code))
      return "身份验证失败：密码不正确，本次未保存。";
    if (/governance_credential\.(forbidden|credential_locked|credential_revoked|not_registered)/.test(code))
      return "身份验证失败：所选核心管理员无权保存或凭证不可用，本次未保存。";
    if (/candidate_storage_unavailable/.test(code)) return "候选存储不可用，无法完成此步骤。";
    if (/candidate_too_large/.test(code)) return "基础人格候选过大，请缩小头像或提示词内容。";
    if (/active_work_mode_delete_forbidden|active_work_modes_change_forbidden/.test(code))
      return "工作状态：不能删除其他会话仍在使用的状态或越权修改其选择。";
    if (/capability_switch_change_forbidden/.test(code)) return "运行能力开关不属于基础人格保存范围。";
    if (/content_apply_unavailable/.test(code)) return "配置应用或持久化步骤中断，保存结果尚未确认；请保留提案编号查询，不要重复提交。";
    if (/content_apply_failed/.test(code)) return "配置应用步骤失败，回执未提供更具体原因；请保留提案编号核对结果。";
    if (/persona_fence_release_failed/.test(code)) return "配置提交后的并发保护释放未确认，请查询提案结果。";
    if (/proposal_state\./.test(code)) {
      const state = code.split(".").at(-1);
      return "提案当前状态为 " + state + (/failed|blocked|rejected/.test(state)
        ? "，历史回执未记录具体失败原因；不会猜测或重复提交。" : "，尚未确认应用；不会重复身份验证。");
    }
    const invalid = code.match(/candidate_input_invalid\.(.+)\.([a-z_]+)$/);
    if (invalid) {
      const path = invalid[1].replace(/^basic_persona\./, "");
      const mode = path.match(/^work_modes\.(\d+)\.(mode_id|title|prompt)$/);
      const fields = { "appearance.ai_name": ["AI 名称", byId("aiName")],
        "appearance.avatar_data_url": ["AI 头像", byId("avatarFile")],
        personality: ["主人格提示词", byId("personality")],
        "work_mode_selection.mode_id": ["当前工作状态", selection],
        "work_mode_selection.scope_key": ["当前会话范围", selection],
        expected_base_revision: ["基础人格版本", null] };
      const suffix = { mode_id: "编号", title: "名称", prompt: "提示词" };
      const row = mode && Array.from(workModes.querySelectorAll(".workModeRow"))[Number(mode[1])];
      const field = mode ? ["工作状态第 " + (Number(mode[1]) + 1) + " 行的" + suffix[mode[2]],
        row?.querySelector({ mode_id: ".modeId", title: ".modeTitle", prompt: ".modePrompt" }[mode[2]])] : fields[path];
      field?.[1]?.setAttribute("aria-invalid", "true");
        const reasons = { string_too_long: "内容过长", string_too_short: "内容不能为空",
        missing: "缺少此字段", int_parsing: "必须为整数", greater_than: "数值太小",
        less_than_equal: "数值超出上限", value_error: "内容无效", extra_forbidden: "包含不支持的字段",
        avatar_data_url_invalid: "图片格式不受支持", avatar_base64_invalid: "图片编码无效", avatar_too_large: "图片超过 1MB" };
      return (field?.[0] || "基础人格字段 " + path) + "：" + (reasons[invalid[2]] || "格式无效") + "，本次未保存。";
    }
    return "操作未完成（" + (/^[a-zA-Z0-9_.-]+$/.test(code) ? code : "响应不可用") + "）。";
  };
  const hostRequest = (action, payload = {}) =>
    beichenGovernanceHostRequest(action, payload);
  const promptDisplay = bindPersonaPromptDisplay(persona.work_modes || [], isCurrent);
  let workModeScope = null;
  const selection = byId("activeWorkModeTarget");
  const selectionState = byId("activeWorkModeState");
  const syncWorkModeOptions = () => {
    const selected = selection.value;
    selection.innerHTML = Array.from(workModes.querySelectorAll(".workModeRow"))
      .map((row) => {
        const id = row.querySelector(".modeId").value;
        const title = row.querySelector(".modeTitle").value;
        return `<option value="${escapeHtml(id)}">${escapeHtml(id)} · ${escapeHtml(title)}</option>`;
      }).join("");
    selection.value = selected;
  };
  workModes.oninput = syncWorkModeOptions;
  const loadCurrentWorkMode = async () => {
    try {
      if (!embedded || window.parent === window)
        throw new Error("请在已登录的易辰桌面中编辑当前工作状态。");
      const current = await beichenSettingsHostRequest("work_mode_read", {});
      if (!isCurrent() || !selection.isConnected) return;
      const target = Number(current.target_work_mode_id);
      if (typeof current.scope_key !== "string" || !current.scope_key ||
          !Number.isSafeInteger(target) || target < 1 ||
          !(persona.work_modes || []).some((item) => Number(item.mode_id) === target))
        throw new Error("当前工作状态回读无效，暂不能保存基础人格。");
      workModeScope = current.scope_key;
      syncWorkModeOptions();
      selection.value = String(target);
      selection.disabled = false;
      selectionState.textContent = "";
    } catch (error) {
      if (isCurrent() && selectionState.isConnected)
        selectionState.textContent = error.message || String(error);
    }
  };
  const saveDraft = async (candidate, label, onApplied) => {
    const modalHost = byId("personaSaveHost"),
      state = byId("state");
    if (modalHost.children.length) return;
    modalHost.innerHTML = `<dialog id="personaSaveDialog" class="xModal small personaSaveDialog" aria-labelledby="personaSaveTitle">
      <h3 id="personaSaveTitle">密码超限保存：${escapeHtml(label)}</h3>
      <label>当前核心管理员<select id="personaSaveVoter"><option value="">正在读取...</option></select></label>
      <label>登录 / 核心管理员密码<input id="personaSavePassword" type="password" autocomplete="current-password"></label>
      <div id="personaSaveError" class="status" role="alert"></div>
      <button id="reviewPersonaConflict" class="secondary" type="button" hidden>核对最新配置</button>
      <textarea id="personaConflictDetails" class="settingsLargeText" aria-label="最新配置与当前草稿差异" readonly hidden></textarea>
      <button id="acceptPersonaRevision" class="secondary" type="button" hidden>已核对，保留草稿并采用此版本号</button>
      <div class="dialogActions"><button id="confirmPersonaSave" type="button" disabled>确认保存</button><button id="cancelPersonaSave" class="secondary" type="button">取消</button></div></dialog>`;
    const dialog = byId("personaSaveDialog"),
      password = byId("personaSavePassword"),
      voter = byId("personaSaveVoter");
    const confirmButton = byId("confirmPersonaSave"),
      cancelButton = byId("cancelPersonaSave"),
      errorHost = byId("personaSaveError");
    let key = JSON.stringify(candidate), reviewed = null;
    const reviewButton = byId("reviewPersonaConflict"), acceptRevision = byId("acceptPersonaRevision"),
      conflictDetails = byId("personaConflictDetails");
    let saving = false, applied = false, lastOutcome = pendingCandidates.get(key)?.outcome || "";
    const close = () => {
      password.value = "";
      dialog.close();
      modalHost.innerHTML = "";
    };
    const cancel = () => {
      if (saving) return;
      close();
      state.textContent = lastOutcome || "已取消保存，草稿保留。";
    };
    cancelButton.onclick = cancel;
    dialog.oncancel = (event) => {
      event.preventDefault();
      cancel();
    };
    dialog.showModal();
    password.focus();
    reviewButton.onclick = async () => {
      if (saving) return;
      reviewButton.disabled = true;
      reviewed = null;
      acceptRevision.hidden = true;
      try {
        const latest = await api("/api/hub/settings?include_prompt_preview=false");
        if (!isBasicPersonaRevision(latest.basic_persona_revision))
          throw new Error("basic_persona_revision_unavailable");
        if (!isCurrent() || !dialog.isConnected) return;
        const draft = candidate.basic_persona, differences = [];
        const compare = (name, current, local) => {
          if (current !== local) differences.push(name + "\n最新配置：" + (current ?? "未设置") + "\n当前草稿：" + (local ?? "未设置"));
        };
        compare("AI 名称", latest.appearance?.ai_name, draft.appearance.ai_name);
        if ((latest.appearance?.avatar_data_url || null) !== draft.appearance.avatar_data_url)
          differences.push("AI 头像：最新配置与当前草稿不同，将使用当前草稿头像。");
        compare("主人格提示词", latest.persona?.personality, draft.personality);
        const currentModes = latest.persona?.work_modes || [];
        for (const mode of draft.work_modes) {
          const current = currentModes.find((item) => Number(item.mode_id) === mode.mode_id);
          compare("工作状态 " + mode.mode_id + " 的名称", current?.title, mode.title);
          compare("工作状态 " + mode.mode_id + " 的提示词", current?.prompt, mode.prompt);
        }
        for (const mode of currentModes)
          if (!draft.work_modes.some((item) => item.mode_id === Number(mode.mode_id)))
            differences.push("工作状态 " + mode.mode_id + "（" + mode.title + "）仅存在于最新配置，当前草稿将删除它。");
        compare("当前工作状态", latest.persona?.active_work_modes?.[draft.work_mode_selection.scope_key], draft.work_mode_selection.mode_id);
        conflictDetails.value = "最新版本：" + latest.basic_persona_revision + "。下列差异将在重新保存时以当前草稿为准；此操作尚未保存。\n\n" +
          (differences.join("\n\n") || "基础人格内容与当前草稿相同，仅版本号发生变化。");
        conflictDetails.hidden = false;
        reviewed = latest;
        acceptRevision.hidden = false;
      } catch (error) {
        errorHost.textContent = "读取冲突详情失败：" + explainError(error) + " 未更改版本号，当前输入仍保留。";
      } finally {
        reviewButton.disabled = false;
      }
    };
    acceptRevision.onclick = () => {
      if (!reviewed || saving) return;
      value = reviewed;
      candidate.basic_persona.expected_base_revision = reviewed.basic_persona_revision;
      key = JSON.stringify(candidate);
      applied = false;
      password.value = "";
      reviewed = null;
      reviewButton.hidden = acceptRevision.hidden = conflictDetails.hidden = true;
      lastOutcome = "已采用核对过的版本号，尚未保存；当前草稿不变，请重新输入密码确认保存。";
      errorHost.textContent = lastOutcome;
      confirmButton.textContent = "确认保存";
      password.focus();
    };
    confirmButton.onclick = async () => {
      if (saving) return;
      const previous = pendingCandidates.get(key);
      applied = Boolean(previous?.applied);
      if (previous?.unknownCreate) {
        password.value = "";
        errorHost.textContent = "候选创建结果尚未确认，未获得提案编号；不会重复创建。请先核对治理记录。当前输入仍保留。";
        return;
      }
      if (!previous && (!voter.value || !password.value)) {
        errorHost.textContent = "请选择当前核心管理员并输入密码。";
        return;
      }
      let stage = previous ? "查询提案" : "创建候选";
      let proposalId = previous?.proposal_id;
      try {
        saving = true;
        confirmButton.disabled = true;
        cancelButton.disabled = true;
        errorHost.textContent = "正在验证并保存...";
        let proposal = previous, failureCode = null, adopted = false;
        if (proposal) {
          const detail = await hostRequest("proposal_get", {
            proposal_id: proposal.proposal_id,
          });
          proposal = detail.proposal || detail;
          failureCode = detail.failure_code || previous.observedApplyFailure;
        } else {
          proposal = await hostRequest("proposal_create", candidate);
        }
        if (!proposal || typeof proposal.proposal_id !== "string")
          throw new Error("beichen.governance.proposal_response_invalid");
        proposalId = proposal.proposal_id;
        pendingCandidates.set(key, proposal);
        if (proposal.state === "pending") {
          if (!voter.value || !password.value) {
            errorHost.textContent = "提案 " + proposalId + " 尚未提交，请选择核心管理员并输入密码后重试。当前输入仍保留。";
            return;
          }
          stage = "验证身份并提交";
          proposal = await hostRequest("credential_override_adopt", {
            voter_person_id: voter.value,
            password: password.value,
            proposal_id: proposal.proposal_id,
          });
          adopted = true;
        }
        if (adopted && proposal.state !== "applied") {
          stage = "查询失败原因";
          const detail = await hostRequest("proposal_get", { proposal_id: proposalId });
          proposal = detail.proposal || detail;
          failureCode = detail.failure_code;
          pendingCandidates.set(key, proposal);
        }
        if (proposal.state !== "applied" && typeof failureCode === "string" && failureCode)
          throw new Error(failureCode);
        if (proposal.state !== "applied")
          throw new Error("beichen.governance.proposal_state." + String(proposal.state));
        applied = true;
        pendingCandidates.set(key, { ...proposal, applied: true });
        stage = "回读配置";
        const saved = await api("/api/hub/settings?include_prompt_preview=false");
        stage = "核对已提交配置";
        const draft = candidate.basic_persona;
        if (saved.persona?.personality !== draft.personality)
          throw new Error("保存校验失败：主人格未按提交内容回读");
        if (saved.appearance?.ai_name !== draft.appearance.ai_name)
          throw new Error("AI 名称未按提交内容回读");
        if ((saved.appearance?.avatar_data_url || null) !== draft.appearance.avatar_data_url)
          throw new Error("AI 头像未按提交内容回读");
        const savedModes = saved.persona?.work_modes || [];
        if (savedModes.length !== draft.work_modes.length)
          throw new Error("工作状态数量未按提交内容回读");
        for (const mode of draft.work_modes) {
          const savedMode = savedModes.find((item) => Number(item.mode_id) === mode.mode_id);
          if (!savedMode) throw new Error("工作状态 " + mode.mode_id + " 未回读");
          if (savedMode.title !== mode.title) throw new Error("工作状态 " + mode.mode_id + " 的名称未按提交内容回读");
          if (savedMode.prompt !== mode.prompt) throw new Error("工作状态 " + mode.mode_id + " 的提示词未按提交内容回读");
        }
        if (Number(saved.persona?.active_work_modes?.[draft.work_mode_selection.scope_key]) !==
            draft.work_mode_selection.mode_id)
          throw new Error("保存校验失败：当前工作状态未按提交内容回读");
        if (!isCurrent() || !dialog.isConnected) return;
        value = saved;
        updateAssistantAppearance(saved.appearance);
        pendingCandidates.delete(key);
        onApplied();
        close();
        state.textContent = label + "已保存并回读确认。";
        promptDisplay.reset(saved.persona?.work_modes || []);
        await promptDisplay.refresh();
      } catch (error) {
        const rawCode = String(error.message || error);
        const code = password.value ? rawCode.replaceAll(password.value, "[redacted]") : rawCode;
        const rejected = /candidate_input_invalid|base_revision_mismatch|context_scope_mismatch|password_invalid|credential_invalid|password_verification_failed|candidate_too_large|governance_credential\.(authentication_failed|forbidden|credential_locked|credential_revoked|not_registered)/.test(code);
        if (/base_revision_mismatch/.test(code)) {
          reviewed = null;
          acceptRevision.hidden = conflictDetails.hidden = true;
          reviewButton.hidden = false;
        }
        if (stage === "创建候选" && !rejected)
          pendingCandidates.set(key, { unknownCreate: true });
        const detail = applied && stage === "核对已提交配置" ? code : explainError(new Error(code));
        lastOutcome = (applied ? "已提交但回读验证失败：" : rejected ? "" : "提交结果尚未确认：") +
          stage + "。" + detail + (proposalId ? " 提案编号：" + proposalId + "。" : "") + " 当前输入仍保留。";
        if (pendingCandidates.has(key))
          pendingCandidates.set(key, { ...pendingCandidates.get(key), outcome: lastOutcome,
            observedApplyFailure: /content_apply_unavailable|content_apply_failed|persona_fence_release_failed/.test(code) ? code : previous?.observedApplyFailure });
        if (isCurrent()) errorHost.textContent = lastOutcome;
        confirmButton.textContent = applied ? "查询保存结果" : proposalId ? "查询并重试保存" : "确认保存";
      } finally {
        password.value = "";
        saving = false;
        if (confirmButton.isConnected) confirmButton.disabled = false;
        if (cancelButton.isConnected) cancelButton.disabled = false;
      }
    };
    try {
      const response = await hostRequest("core_list", {
        limit: 100,
        offset: 0,
      });
      if (!isCurrent() || !voter.isConnected) return;
      const records = Array.isArray(response)
        ? response
        : response.records || [];
      const active = records.filter((item) => item.status === "active");
      voter.innerHTML =
        (active.length === 1
          ? ""
          : '<option value="">选择当前核心管理员</option>') +
        active
          .map(
            (item) =>
              `<option value="${escapeHtml(item.person_id)}">${escapeHtml(item.person_id)}</option>`,
          )
          .join("");
      confirmButton.disabled = active.length === 0;
      if (!active.length) errorHost.textContent = "当前没有可用的核心管理员。";
    } catch (error) {
      if (isCurrent() && errorHost.isConnected)
        errorHost.textContent = "读取核心管理员失败：" + explainError(error) + " 当前输入仍保留。";
    }
  };
  byId("addMode").onclick = () => {
    const ids = new Set(
      Array.from(workModes.querySelectorAll(".modeId")).map((input) =>
        Number(input.value),
      ),
    );
    let modeId = 1;
    while (ids.has(modeId)) modeId++;
    if (modeId > 65535) {
      byId("state").textContent = "没有可用的工作状态编号。";
      return;
    }
    workModes.insertAdjacentHTML(
      "beforeend",
      modeRow(
        { mode_id: modeId, title: "工作状态 " + modeId, prompt: "" },
        true,
      ),
    );
    syncWorkModeOptions();
  };
  let currentAvatar = avatarDataUrl, avatarReadVersion = 0, avatarReading = false, avatarError = "";
  const avatarPreview = () => byId("avatarPreview");
  byId("avatarFile").onchange = async () => {
    const state = byId("state");
    const file = byId("avatarFile").files && byId("avatarFile").files[0];
    if (!file) return;
    const version = ++avatarReadVersion;
    avatarReading = true;
    avatarError = "";
    try {
      if (!["image/png", "image/jpeg", "image/webp", "image/gif"].includes(file.type))
        throw new Error("AI 头像：仅支持 PNG、JPEG、WebP 或 GIF 图片。");
      if (file.size > 1024 * 1024) throw new Error("头像图片不能超过 1MB");
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("头像读取失败"));
        reader.readAsDataURL(file);
      });
      if (version !== avatarReadVersion || !isCurrent()) return;
      currentAvatar = dataUrl;
      avatarPreview().src = dataUrl;
      state.textContent = "头像已选择，保存后生效";
    } catch (error) {
      if (version === avatarReadVersion) state.textContent = avatarError = error.message;
    } finally {
      if (version === avatarReadVersion) avatarReading = false;
    }
  };
  byId("clearAvatar").onclick = () => {
    avatarReadVersion++;
    avatarReading = false;
    avatarError = "";
    currentAvatar = null;
    byId("avatarFile").value = "";
    avatarPreview().removeAttribute("src");
    byId("state").textContent = "头像已清除，保存后生效";
  };
  byId("saveBasicPersona").onclick = async () => {
    const state = byId("state");
    try {
      for (const field of host.querySelectorAll('[aria-invalid="true"]'))
        field.removeAttribute("aria-invalid");
      if (avatarReading || avatarError)
        fieldError(byId("avatarFile"), avatarReading ? "AI 头像仍在读取，请稍后保存。" : avatarError);
      const personality = byId("personality").value;
      const aiName = byId("aiName").value.trim();
      if (!aiName || aiName.length > 32) fieldError(byId("aiName"), "AI 名称：请填写 1–32 个字符。");
      if (!personality.trim() || personality.length > 32768)
        fieldError(byId("personality"), "主人格提示词：不能为空，且不能超过 32768 个字符。");
      const seen = new Set();
      const modes = Array.from(workModes.querySelectorAll(".workModeRow")).map((row, index) => {
        const modeId = Number(row.querySelector(".modeId").value);
        const title = row.querySelector(".modeTitle").value.trim();
        const prompt = row.querySelector(".modePrompt").value;
        if (!Number.isInteger(modeId) || modeId < 1 || modeId > 65535 || seen.has(modeId))
          fieldError(row.querySelector(".modeId"), "工作状态第 " + (index + 1) + " 行的编号：必须为不重复的整数（1–65535）。");
        if (!title || title.length > 128)
          fieldError(row.querySelector(".modeTitle"), "工作状态 " + modeId + " 的名称：请填写 1–128 个字符。");
        if (prompt.length > 32768)
          fieldError(row.querySelector(".modePrompt"), "工作状态 " + modeId + " 的提示词：不能超过 32768 个字符。");
        seen.add(modeId);
        return { mode_id: modeId, title, prompt };
      });
      const revision = value.basic_persona_revision;
      if (!isBasicPersonaRevision(revision))
        throw new Error("基础人格版本不可用，请重新打开页面。");
      if (!workModeScope) await loadCurrentWorkMode();
      const selectedMode = Number(selection.value);
      if (!workModeScope || !Number.isSafeInteger(selectedMode) || !seen.has(selectedMode))
        fieldError(selection, "当前工作状态：未能确认会话范围或所选编号，请先读取有效状态。本次未保存。");
      await saveDraft({
        kind: "persona_update",
        reason: "设置页统一保存基础人格",
        basic_persona: {
          expected_base_revision: revision,
          appearance: {
            ai_name: aiName,
            avatar_data_url: currentAvatar,
          },
          personality,
          work_modes: modes,
          work_mode_selection: { scope_key: workModeScope, mode_id: selectedMode },
        },
      }, "基础人格", () => {
        for (const input of workModes.querySelectorAll(".modeId")) input.readOnly = true;
      });
    } catch (error) {
      if (isCurrent()) state.textContent = error.message;
    }
  };
  await Promise.all([promptDisplay.refresh(), loadCurrentWorkMode()]);
  return value;
}

function bindPersonaPromptDisplay(modes, isCurrent = () => true) {
  let generation = 0;
  const cache = new Map();
  const sourceInput = byId("promptSource"), modeInput = byId("promptWorkMode");
  const content = byId("personaPromptContent"), metadata = byId("promptMetadata");
  const tokenInfo = byId("promptTokenInfo");
  sourceInput.value = "configuration";
  const reset = (nextModes) => {
    generation++;
    cache.clear();
    const selected = Number(modeInput.value);
    modeInput.innerHTML = nextModes.map((item) =>
      `<option value="${escapeHtml(item.mode_id)}">${escapeHtml(item.mode_id)} · ${escapeHtml(item.title)}</option>`,
    ).join("");
    modeInput.value = String(nextModes.some((item) => Number(item.mode_id) === selected)
      ? selected : (nextModes[0]?.mode_id || 1));
  };
  const refresh = async (force = false) => {
    const current = ++generation;
    const source = sourceInput.value;
    const workModeId = Number(modeInput.value);
    metadata.textContent = "正在读取...";
    const request = {
      section: "personality",
      source,
      work_mode_id: workModeId,
    };
    let value;
    try {
      const desktopHostAvailable = embedded && window.parent !== window;
      if (!desktopHostAvailable && source !== "configuration")
        throw new Error("最近实际调用仅可在易辰桌面身份桥中读取");
      const key = JSON.stringify(request);
      if (force) cache.delete(key);
      if (!cache.has(key)) cache.set(key, desktopHostAvailable
        ? beichenSettingsHostRequest("prompt_read", request)
        : api(
            "/api/hub/prompts?section=personality&source=configuration&work_mode_id=" +
              encodeURIComponent(workModeId),
          ));
      const pending = cache.get(key);
      try {
        value = await pending;
      } catch (error) {
        if (cache.get(key) === pending) cache.delete(key);
        throw error;
      }
    } catch (error) {
      if (current === generation && isCurrent() && content.isConnected) {
        metadata.textContent = error.message || String(error);
        content.value = "";
        tokenInfo.innerHTML = "";
      }
      return;
    }
    if (current !== generation || !isCurrent() || !content.isConnected) return;
    content.value = String(value.content || "");
    metadata.textContent =
      value.state === "available"
        ? `${value.source === "latest" ? "实际调用" : "配置投影"} · ${value.created_at || "未记录"}${value.snapshot_id ? " · " + value.snapshot_id : ""}`
        : `不可用 · ${value.reason_code || "未提供原因"}`;
    tokenInfo.innerHTML =
      `<div class="summaryItem"><span>脚本预估</span><strong>${escapeHtml(value.token_estimate ?? 0)}</strong></div>
      <div class="summaryItem"><span>估算口径</span><strong>${escapeHtml(value.token_estimate_kind || "未报告")}</strong></div>
      <div class="summaryItem"><span>包含工具 Schema</span><strong>${value.includes_tool_schemas ? "是" : "否"}</strong></div>`;
  };
  sourceInput.onchange = () => refresh();
  modeInput.onchange = () => refresh();
  byId("refreshPersonaPrompt").onclick = () => refresh(true);
  reset(modes);
  return { refresh, reset };
}

async function loadPersonaV3() {
  if (v3View === "persona-runtime") {
    await loadModule01RuntimeSettings(app);
    const modelSection =
      byId("saveModule01Model")?.closest(".settingsFormGroup");
    if (modelSection) modelSection.remove();
    const heading = app.querySelector(".settingsPageHeader h2");
    if (heading) heading.textContent = "运行参数";
    return;
  }
  return loadHub(app);
}
