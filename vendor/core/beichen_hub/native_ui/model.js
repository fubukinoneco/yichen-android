function personalityModelSaveRevision(model, previous = {}) {
  const revision = model.revision;
  const writable =
    (model.status === "ready" && revision >= 1) ||
    (model.status === "missing" &&
      model.failure_reason === "file_missing" &&
      revision === 0);
  if (
    !writable ||
    !Number.isSafeInteger(revision) ||
    !Number.isSafeInteger(model.user_max_concurrency) ||
    model.user_max_concurrency < 1
  )
    throw new Error("当前人格模型缺少可用 revision 或并发投影，不能安全保存");
  // A bootstrap projection is not an edited, revisioned configuration.
  if (
    previous.status === "ready" &&
    Number.isSafeInteger(previous.revision) &&
    previous.revision >= 1 &&
    previous.revision !== revision
  )
    throw new Error("人格模型设置已变化，已刷新状态；请核对当前选择后重试");
  return revision;
}

async function loadForgeChannels() {
  let value = await api("/api/llm/channels");
  const settingsEndpoint = "/api/settings";
  let settings = await api(settingsEndpoint);
  let runtimeSettings = await api("/api/module01/settings");
  const v3ModelMode =
    /^model-(home|chat|vision|stt|tts|embedding|rerank)$/.test(v3View);
  const channelSurfaceName = "模型渠道";
  const channelNoun = "模型渠道";
  const channelSurfaceDescription = "配置模型渠道连接与模型库存。";
  const channelIdentifierPattern = /^[!-~]{1,128}$/;
  const clone = (value) => JSON.parse(JSON.stringify(value));
  let selectedRoleChannel = null;
  const channelPage = { page: 1, pageSize: DEFAULT_PAGE_SIZE };
  const modelPage = { page: 1, pageSize: DEFAULT_PAGE_SIZE };
  const protocolOnlyOperations = new Set([
    "image_generation",
    "video_generation",
  ]);
  const operations = () =>
    (value.operations || []).filter(
      (operation) => !protocolOnlyOperations.has(operation),
    );
  const opLabel = (operation) =>
    ({
      chat: "对话模型",
      image_understanding: "视觉模型",
      text_to_speech: "TTS 模型",
      speech_to_text: "STT 模型",
      embedding: "Embedding 模型",
      rerank: "Rerank 模型",
      image_generation: "图像生成模型",
      video_generation: "视频生成模型",
    })[operation] || operation;
  const parseObject = (id, name) => {
    const text = byId(id).value.trim();
    if (!text) return {};
    const parsed = JSON.parse(text);
    if (!parsed || Array.isArray(parsed) || typeof parsed !== "object")
      throw new Error(name + " 必须是 JSON 对象");
    return parsed;
  };
  const routeUsable = (route) => route.credential_ready !== false;
  const routeOption = (route, selected) => {
    const usable = routeUsable(route);
    const suffix = !usable
      ? " - API Key 未配置"
      : !route.enabled
        ? " - 保存后启用"
        : "";
    return `<option value="${escapeHtml(routeValue(route))}" ${usable ? "" : "disabled"} ${
      routeValue(route) === selected ? "selected" : ""
    }>${escapeHtml(routeLabel(route) + suffix)}</option>`;
  };
  const roleRoutes = (role) => (settings.role_routes || {})[role] || [];
  const eligibleRoleRoutes = (role) => roleRoutes(role).filter(routeUsable);
  const roleOptionHtml = (role, allowBlank = false) => {
    const current = (settings.roles || {})[role] || null;
    const selected = current ? routeValue(current) : "";
    const blank = allowBlank ? '<option value="">不指定模型</option>' : "";
    return (
      blank +
      roleRoutes(role)
        .map((route) => routeOption(route, selected))
        .join("")
    );
  };
  const rolePages = {
    ...(v3ModelMode
      ? {
          home: {
            label: "首页",
            description: "集中管理默认模型、角色总开关与视觉角色参数。",
          },
        }
      : {}),
    chat: {
      label: "对话渠道",
      description: v3ModelMode
        ? "只管理对话渠道连接与模型库存。"
        : "默认对话模型与回退模型；本页管理全部对话渠道。",
    },
    vision: {
      label: "视觉渠道",
      description: v3ModelMode
        ? "只管理视觉渠道连接与模型库存。"
        : "视觉转述开关与提示词；本页管理全部视觉渠道。",
    },
    tts: {
      label: "语音合成渠道",
      description: v3ModelMode
        ? "只管理语音合成渠道连接、音色参数与模型库存。"
        : "语音合成开关；音色由各渠道自己控制；本页管理全部 TTS 渠道。",
    },
    stt: {
      label: "语音识别渠道",
      description: v3ModelMode
        ? "只管理语音识别渠道连接与模型库存。"
        : "语音识别开关；本页管理全部 STT 渠道。",
    },
    embedding: {
      label: "向量渠道",
      description: v3ModelMode
        ? "只管理向量渠道连接与模型库存。"
        : "向量化模型绑定；本页管理全部 Embedding 渠道。",
    },
    rerank: {
      label: "重排渠道",
      description: v3ModelMode
        ? "只管理重排渠道连接与模型库存。"
        : "重排模型绑定；本页管理全部 Rerank 渠道。",
    },
  };
  const roleOperationMap = {
    chat: "chat",
    vision: "image_understanding",
    tts: "text_to_speech",
    stt: "speech_to_text",
    embedding: "embedding",
    rerank: "rerank",
  };
  const roleTemplateDefaults = {
    volcengine: {
      vision: {},
      tts: {
        resource_id: "seed-tts-2.0",
        tts_format: "pcm",
        tts_sample_rate: 24000,
      },
      stt: { stt_resource_id: "volc.seedasr.sauc.duration" },
    },
  };
  const roleBaseUrls = {
    volcengine: {
      tts: "wss://openspeech.bytedance.com/api/v3/plan/tts/bidirection",
      stt: "wss://openspeech.bytedance.com/api/v3/plan/sauc/bigmodel_async",
    },
  };
  const providerRoles = {
    openai: ["chat"],
    deepseek: ["chat"],
    ollama: ["chat"],
    qwen: ["chat", "tts", "stt", "embedding"],
    glm: ["chat", "embedding", "rerank"],
    volcengine: ["chat", "vision", "tts", "stt", "embedding"],
  };
  const switchableRoles = new Set(["vision", "tts", "stt"]);
  let activeTab = v3ModelMode ? v3View.slice("model-".length) : "chat";
  const bindingFrom = (id, enabled = true) => {
    const raw = byId(id).value;
    if (!raw) return null;
    const [channel_id, model_id] = parseRouteValue(raw);
    return { enabled, channel_id, model_id };
  };
  const roleChannels = () =>
    activeTab === "home"
      ? []
      : value.channels.filter((channel) => channel.channel_role === activeTab);
  const selectedRoleChannelId = () => selectedRoleChannel?.channel_id || null;

  const render = () => {
    const pageDefinition = rolePages[activeTab] || {
      label: channelSurfaceName,
      description: channelSurfaceDescription,
    };
    app.innerHTML = `<div class="pageShell${v3ModelMode ? " v3ModelPage" : ""}"><header class="pageIntro"><div><h2>${escapeHtml(activeTab === "home" ? "模型渠道首页" : pageDefinition.label)}</h2></div>
      <span id="routeState" class="statusPill"></span></header>
      <div class="configLayout"><aside class="configNav"><header><strong>模型与渠道</strong></header>
        ${Object.entries(rolePages)
          .map(
            ([key, page]) => `
          <button class="${activeTab === key ? "active" : ""}" data-tab="${key}" type="button">${escapeHtml(page.label)}</button>`,
          )
          .join("")}
        </aside>
        <div class="configBody"><section class="configSection" id="rolePage"></section></div></div>
      <div id="channelModalHost"></div></div>`;
    document.querySelectorAll(".configNav button[data-tab]").forEach(
      (button) =>
        (button.onclick = () => {
          if (v3ModelMode) {
            goV3("model-" + button.dataset.tab);
            return;
          }
          activeTab = button.dataset.tab;
          selectedRoleChannel = null;
          render();
        }),
    );
    renderRolePage();
    const routeState = byId("routeState");
    const roles = settings.roles || {};
    const configuredPrimary = roles.primary_chat || null;
    const current = configuredPrimary ? routeValue(configuredPrimary) : "";
    const runnableSelected = !!settings.selected;
    const hasEligible = eligibleRoleRoutes("primary_chat").length > 0;
    routeState.textContent = runnableSelected
      ? "当前模型可用"
      : current
        ? "已配置，保存后将启用渠道"
        : hasEligible
          ? "请选择默认模型"
          : "没有已配置 API Key 的对话模型";
    routeState.className = "statusPill " + (runnableSelected ? "good" : "warn");
    if (v3ModelMode) {
      ensureV3RefreshToolbar();
      mountV3PageFrame();
    }
  };
  const roleBindingFields = (roles) => {
    if (activeTab === "chat") {
      return `<label class="field"><span>唯一人格对话模型</span><select id="rolePrimary">${roleOptionHtml("primary_chat")}</select></label>`;
    }
    if (activeTab === "vision") {
      return `<label class="field"><span><input id="visionRoleEnabled" type="checkbox" ${roles.vision?.enabled ? "checked" : ""}> 启用视觉转述</span><select id="roleVision">${roleOptionHtml("vision")}</select></label>
        <label class="field"><span>转述提示词</span><input id="roleVisionPrompt" maxlength="2000"
          value="${escapeHtml(roles.vision?.caption_prompt || "")}" placeholder="请直接简短描述这张图片"></label>`;
    }
    if (activeTab === "tts") {
      return `<label class="field"><span><input id="ttsRoleEnabled" type="checkbox" ${roles.tts?.enabled === true ? "checked" : ""}> 启用 TTS</span><select id="roleTts">${roleOptionHtml("tts")}</select></label>
        <p class="muted" style="grid-column:1/-1">音色由各 TTS 渠道自己控制：请在本页下方对应渠道的“默认音色”中填写该渠道官方文档中的音色名。</p>`;
    }
    if (activeTab === "stt") {
      return `<label class="field"><span><input id="sttRoleEnabled" type="checkbox" ${roles.stt?.enabled === true ? "checked" : ""}> 启用 STT</span><select id="roleStt">${roleOptionHtml("stt")}</select></label>`;
    }
    if (activeTab === "embedding") {
      return `<label class="field"><span>Embedding 模型</span><select id="roleEmbedding">${roleOptionHtml("embedding", true)}</select></label>`;
    }
    return `<label class="field"><span>Rerank 模型</span><select id="roleRerank">${roleOptionHtml("rerank", true)}</select></label>`;
  };
  const modelBindingFrom = (id, enabled = true, required = false) => {
    const raw = byId(id).value;
    if (!raw) {
      if (required) throw new Error("人格对话模型必须选择一条可用路由");
      return null;
    }
    const [channel_id, model_id] = parseRouteValue(raw);
    return { enabled, channel_id, model_id };
  };
  const comparableBinding = (value) => {
    if (!value) return null;
    return {
      enabled: value.enabled !== false,
      channel_id: String(value.channel_id || ""),
      model_id: String(value.model_id || ""),
      ...(Object.prototype.hasOwnProperty.call(value, "caption_prompt")
        ? { caption_prompt: value.caption_prompt || null }
        : {}),
    };
  };
  const sameBinding = (expected, actual) =>
    JSON.stringify(comparableBinding(expected)) ===
    JSON.stringify(comparableBinding(actual));
  const roleSummary = (role) => {
    if (role === "primary_chat") {
      const current = runtimeSettings.personality_model?.binding;
      if (!current) return "未绑定";
      return `${current.channel_id || "未知渠道"} / ${current.model_id || "未知模型"} · ${runtimeSettings.personality_model?.status || "unknown"}`;
    }
    const current = (settings.roles || {})[role];
    if (!current) return "未绑定";
    const state = current.enabled === false ? "已停用" : "已绑定";
    return `${current.channel_id || "未知渠道"} / ${current.model_id || "未知模型"} · ${state}`;
  };
  const renderModelHome = (roles) => {
    const box = byId("rolePage");
    box.className = "v3ModelHome";
    box.innerHTML = `<section class="modelSetupGuide" aria-labelledby="modelSetupTitle">
      <h3 id="modelSetupTitle">模型渠道设置方法</h3>
      <ol class="modelSetupSteps">
        <li><span class="modelSetupNumber" aria-hidden="true">1</span><div><strong>配置对话模型</strong><p>在“对话渠道”中设置连接、API Key 和模型。</p></div></li>
        <li><span class="modelSetupNumber" aria-hidden="true">2</span><div><strong>保存人格对话模型</strong><p>回到本页选择模型，点击“保存人格对话模型”。</p></div></li>
        <li><span class="modelSetupNumber" aria-hidden="true">3</span><div><strong>按需配置其他模型</strong><p>前往视觉、语音、向量或重排渠道设置模型。</p></div></li>
        <li><span class="modelSetupNumber" aria-hidden="true">4</span><div><strong>选择并启用</strong><p>在本页选择专用模型；如有开关，开启后保存。</p></div></li>
      </ol>
    </section><section class="surface"><header class="sectionHeader"><div><h3>人格对话模型</h3>
        <p>模型绑定与并发参数分别管理。</p></div></header>
        <div class="sectionBody"><div class="fieldGrid"><label class="field"><span>选择模型</span><select id="rolePrimaryHome">${roleOptionHtml("primary_chat")}</select></label>
          <div class="field"><span>当前并发</span><strong>${escapeHtml(runtimeSettings.personality_model?.user_max_concurrency ?? "unknown")}</strong><small>在“运行参数”中单独保存。</small></div></div>
        <div class="formActions"><button id="savePrimaryModel" type="button">保存人格对话模型</button><div id="primaryModelAction" class="status"></div></div></div>
      </section>
      <section class="surface"><header class="sectionHeader"><div><h3>专用模型与角色控制</h3>
        <p>视觉、语音、向量和重排模型。</p></div></header>
        <div class="sectionBody"><div class="v3ModelHomeGrid">
          <label class="field"><span><input id="visionRoleEnabledHome" type="checkbox" ${roles.vision?.enabled ? "checked" : ""}> 启用视觉转述</span><select id="roleVisionHome">${roleOptionHtml("vision", true)}</select></label>
          <label class="field"><span>视觉转述提示词</span><input id="roleVisionPromptHome" maxlength="2000" value="${escapeHtml(roles.vision?.caption_prompt || "")}" placeholder="请直接简短描述这张图片"></label>
          <label class="field"><span><input id="sttRoleEnabledHome" type="checkbox" ${roles.stt?.enabled === true ? "checked" : ""}> 启用语音识别</span><select id="roleSttHome">${roleOptionHtml("stt", true)}</select></label>
          <label class="field"><span><input id="ttsRoleEnabledHome" type="checkbox" ${roles.tts?.enabled === true ? "checked" : ""}> 启用语音合成</span><select id="roleTtsHome">${roleOptionHtml("tts", true)}</select></label>
          <label class="field"><span>向量模型</span><select id="roleEmbeddingHome">${roleOptionHtml("embedding", true)}</select></label>
          <label class="field"><span>重排模型</span><select id="roleRerankHome">${roleOptionHtml("rerank", true)}</select></label>
        </div>
        <div class="formActions"><button id="saveSpecialistModels" type="button">保存专用模型与角色控制</button><div id="specialistModelAction" class="status"></div></div></div>
      </section>
      <section class="surface"><header class="sectionHeader"><div><h3>生效状态</h3></div></header>
        <div class="sectionBody"><div class="summaryGrid">
          ${[
            ["primary_chat", "人格对话"],
            ["vision", "视觉"],
            ["stt", "语音识别"],
            ["tts", "语音合成"],
            ["embedding", "向量"],
            ["rerank", "重排"],
          ]
            .map(
              ([role, label]) =>
                `<div class="summaryItem"><span>${escapeHtml(label)}</span><strong>${escapeHtml(roleSummary(role))}</strong></div>`,
            )
            .join("")}
        </div></div></section>
      <section class="v3ReadonlyBlock"><strong>语音收发</strong><span>QQ 语音回复设置位于“消息回复规则”。</span></section>`;
    byId("savePrimaryModel").onclick = async () => {
      const button = byId("savePrimaryModel"),
        state = byId("primaryModelAction");
      let submitted = false;
      try {
        const primary = modelBindingFrom("rolePrimaryHome", true, true);
        const previous = runtimeSettings.personality_model || {};
        button.disabled = true;
        state.textContent = "正在读取人格模型最新状态...";
        runtimeSettings = await api("/api/module01/settings");
        const runtime = runtimeSettings.personality_model || {};
        const expected_revision = personalityModelSaveRevision(runtime, previous);
        const user_max_concurrency = runtime.user_max_concurrency;
        state.textContent = "正在切换人格模型并回读...";
        const requestPayload = {
          action: "update_personality_runtime",
          expected_revision,
          personality_model: {
            channel_id: primary.channel_id,
            model_id: primary.model_id,
            user_max_concurrency,
          },
        };
        const saved = await api(
          "/api/module01/settings",
          jsonBody(requestPayload),
        );
        submitted = true;
        const confirmed = await api("/api/module01/settings");
        const savedBinding = saved.settings?.personality_model?.binding;
        const confirmedBinding = confirmed.personality_model?.binding;
        if (
          !sameBinding(primary, savedBinding) ||
          !sameBinding(primary, confirmedBinding)
        )
          throw new Error("保存校验失败：人格对话模型未按提交内容回读");
        runtimeSettings = confirmed;
        settings = await api(settingsEndpoint);
        value = await api("/api/llm/channels");
        render();
        const fresh = byId("primaryModelAction");
        if (fresh) fresh.textContent = "人格对话模型已保存并回读确认";
      } catch (error) {
        const current = byId("primaryModelAction") || state;
        current.textContent =
          (submitted ? "设置已提交，但未能确认最新状态：" : "保存失败：") +
          (error.message || String(error)) +
          "；当前输入仍保留。";
        current.className = "status bad";
      } finally {
        if (byId("savePrimaryModel")) byId("savePrimaryModel").disabled = false;
      }
    };
    byId("saveSpecialistModels").onclick = async () => {
      const button = byId("saveSpecialistModels"),
        state = byId("specialistModelAction");
      let submitted = false;
      try {
        const rolesPayload = {
          vision: modelBindingFrom(
            "roleVisionHome",
            byId("visionRoleEnabledHome").checked,
          ),
          stt: modelBindingFrom(
            "roleSttHome",
            byId("sttRoleEnabledHome").checked,
          ),
          tts: modelBindingFrom(
            "roleTtsHome",
            byId("ttsRoleEnabledHome").checked,
          ),
          embedding: modelBindingFrom("roleEmbeddingHome"),
          rerank: modelBindingFrom("roleRerankHome"),
        };
        if (rolesPayload.vision)
          rolesPayload.vision.caption_prompt =
            byId("roleVisionPromptHome").value.trim() || null;
        button.disabled = true;
        state.textContent = "正在保存专用模型并核对...";
        const saved = await api(
          settingsEndpoint,
          jsonBody({ roles: rolesPayload }),
        );
        submitted = true;
        const confirmed = await api(settingsEndpoint);
        for (const [role, expected] of Object.entries(rolesPayload)) {
          if (
            !sameBinding(expected, (saved.roles || {})[role]) ||
            !sameBinding(expected, (confirmed.roles || {})[role])
          )
            throw new Error("保存校验失败：" + role + " 未回读为提交的绑定");
        }
        settings = confirmed;
        runtimeSettings = await api("/api/module01/settings");
        value = await api("/api/llm/channels");
        render();
        const fresh = byId("specialistModelAction");
        if (fresh) fresh.textContent = "专用模型与角色控制已回读确认";
      } catch (error) {
        const current = byId("specialistModelAction") || state;
        current.textContent =
          (submitted ? "设置已提交，但未能确认最新状态：" : "保存失败：") +
          (error.message || String(error));
        current.className = "status bad";
      } finally {
        if (byId("saveSpecialistModels"))
          byId("saveSpecialistModels").disabled = false;
      }
    };
  };
  const renderRolePage = () => {
    const roles = settings.roles || {};
    const page = rolePages[activeTab];
    const box = byId("rolePage");
    if (!page) {
      box.innerHTML = "";
      return;
    }
    if (activeTab === "home") {
      renderModelHome(roles);
      return;
    }
    const roleOp = roleOperationMap[activeTab];
    const roleChannelList = roleChannels();
    if (
      selectedRoleChannel &&
      !roleChannelList.some(
        (channel) => channel.channel_id === selectedRoleChannel.channel_id,
      )
    ) {
      selectedRoleChannel = null;
    }
    if (!selectedRoleChannel)
      selectedRoleChannel = roleChannelList[0]
        ? clone(roleChannelList[0])
        : null;
    const bindingSection = v3ModelMode
      ? ""
      : `<div class="configSectionBody"><div class="fieldGrid">${roleBindingFields(roles)}</div>
      <div class="formActions"><button id="saveRole">保存${escapeHtml(page.label)}绑定</button></div></div>`;
    box.innerHTML = `<header class="sectionHeader"><div><h3>${escapeHtml(page.label)}</h3>
      <p>${escapeHtml(page.description)}</p></div>
      <span id="roleState" class="statusPill"></span></header>
      ${bindingSection}
      <section class="surface" style="margin-top:14px"><header class="sectionHeader"><div><h3>${escapeHtml(page.label)}渠道</h3>
        <p>本页只管理 ${escapeHtml(page.label)} 渠道；新增渠道会自动归类为 ${escapeHtml(opLabel(roleOp))}。</p></div>
        <button id="roleNewChannel">新增${escapeHtml(page.label)}渠道</button></header>
        <div class="sectionBody"><div class="masterDetail">
          <aside class="masterPane"><div id="roleChannelList" class="masterList"></div><div id="roleChannelPager"></div>
            <div id="roleChannelState" class="status"></div></aside>
          <section class="detailPane"><div id="roleChannelEditor"></div></section></div></div></section>`;
    const state = byId("roleState");
    state.textContent = v3ModelMode ? "默认模型与角色开关在首页管理" : "未保存";
    state.className = "statusPill " + (v3ModelMode ? "good" : "warn");
    const saveRole = byId("saveRole");
    if (saveRole)
      saveRole.onclick = async () => {
        const button = byId("saveRole");
        try {
          const rolesPayload = {};
          if (activeTab === "chat") {
            if (!byId("rolePrimary").value)
              throw new Error("必须选择默认对话模型");
            rolesPayload.primary_chat = bindingFrom("rolePrimary");
          } else if (activeTab === "vision") {
            const vision = bindingFrom(
              "roleVision",
              byId("visionRoleEnabled").checked,
            );
            if (vision)
              vision.caption_prompt =
                byId("roleVisionPrompt").value.trim() || null;
            rolesPayload.vision = vision;
          } else if (activeTab === "tts") {
            rolesPayload.tts = bindingFrom(
              "roleTts",
              byId("ttsRoleEnabled").checked,
            );
          } else if (activeTab === "stt") {
            rolesPayload.stt = bindingFrom(
              "roleStt",
              byId("sttRoleEnabled").checked,
            );
          } else if (activeTab === "embedding") {
            rolesPayload.embedding = bindingFrom("roleEmbedding");
          } else {
            rolesPayload.rerank = bindingFrom("roleRerank");
          }
          button.disabled = true;
          settings = await api(
            settingsEndpoint,
            jsonBody({ roles: rolesPayload }),
          );
          value = await api("/api/llm/channels");
          render();
          const fresh = byId("roleState");
          if (fresh) {
            fresh.textContent = "已保存";
            fresh.className = "statusPill good";
          }
        } catch (error) {
          state.textContent = error.message;
          state.className = "statusPill bad";
        } finally {
          if (byId("saveRole")) byId("saveRole").disabled = false;
        }
      };
    byId("roleNewChannel").onclick = openRoleNewChannelDialog;
    renderRoleChannelList();
    renderRoleEditor();
  };
  const renderRoleChannelList = () => {
    const list = byId("roleChannelList");
    if (!list) return;
    const channels = roleChannels();
    const normalized = normalizePageState(channelPage, channels.length);
    const visible = channels.slice(
      (normalized.page - 1) * normalized.pageSize,
      normalized.page * normalized.pageSize,
    );
    list.innerHTML = visible.length
      ? visible
          .map(
            (channel) => `
      <button class="selectChannel ${channel.channel_id === selectedRoleChannelId() ? "selected" : ""}" data-id="${escapeHtml(channel.channel_id)}">
      ${escapeHtml(channel.channel_id)}<span>${escapeHtml(channel.provider_id + " / " + channel.adapter)}
      · ${channel.enabled ? "启用" : "停用"} · ${channel.models.length} 个模型</span></button>`,
          )
          .join("")
      : '<div class="emptyState">本页还没有渠道，点上方按钮新增。</div>';
    document.querySelectorAll("#roleChannelList .selectChannel").forEach(
      (button) =>
        (button.onclick = () => {
          selectedRoleChannel = clone(
            value.channels.find(
              (item) => item.channel_id === button.dataset.id,
            ) || null,
          );
          modelPage.page = 1;
          renderRoleChannelList();
          renderRoleEditor();
        }),
    );
    renderPager(
      byId("roleChannelPager"),
      channelPage,
      channels.length,
      (next) => {
        Object.assign(channelPage, next);
        renderRoleChannelList();
      },
      { label: "渠道" },
    );
  };
  const renderRoleEditor = () => {
    const box = byId("roleChannelEditor");
    const channel = selectedRoleChannel;
    if (!channel) {
      box.innerHTML =
        '<div class="emptyState">从左侧选择本页渠道，或新增一条。</div>';
      return;
    }
    const roleOp = roleOperationMap[activeTab];
    const locked = channel.system_managed === true;
    const advancedFields = v3ModelMode
      ? '<div class="v3ReadonlyBlock"><strong>高级连接参数</strong><span>沿用已保存值。</span></div>'
      : `<details class="advancedFields"><summary>请求头与供应商选项</summary><div class="fieldGrid">
          <label class="field"><span>Headers JSON</span><textarea id="headersJson">${escapeHtml(JSON.stringify(channel.headers || {}, null, 2))}</textarea></label>
          <label class="field"><span>Options JSON</span><textarea id="optionsJson">${escapeHtml(JSON.stringify(channel.options || {}, null, 2))}</textarea></label>
        </div></details>`;
    box.innerHTML = `<fieldset class="managedEditor" ${locked ? "disabled" : ""}><header class="sectionHeader"><div><h2>${escapeHtml(channel.channel_id || "新渠道")}</h2>
      <p>${channel.channel_id ? "渠道 ID 保存后不可更改。" : "完成配置并保存后，渠道才会加入运行时。"}</p></div>
      <label class="toggleOption"><input id="enabled" type="checkbox" ${channel.enabled ? "checked" : ""}>启用渠道</label></header>
      <div class="sectionBody"><div class="fieldGrid">
        <label class="field"><span>渠道 ID</span><input id="chId" value="${escapeHtml(channel.channel_id || "")}" readonly></label>
        <label class="field"><span>类型</span><input value="${escapeHtml(opLabel(roleOp))}" readonly></label>
        <label class="field"><span>供应商 ID</span><input id="providerId" value="${escapeHtml(channel.provider_id || "")}"></label>
        <label class="field"><span>适配器</span><input id="adapter" value="${escapeHtml(channel.adapter || "")}" readonly></label>
        <label class="field"><span>最大并发</span><input id="maxConcurrent" type="number" min="1" value="${escapeHtml(channel.max_concurrent ?? 1)}"></label>
        <label class="field"><span>Base URL</span><input id="baseUrl" value="${escapeHtml(channel.base_url || "")}"></label>
        <label class="field"><span>API Key</span>
          <input id="apiKey" type="password" autocomplete="new-password" spellcheck="false"
            ${channel.auth_kind === "none" ? "disabled" : ""}
            placeholder="${channel.api_key_present ? "已保存直填 Key，留空保持不变" : channel.credential_ref_present ? "检测到旧版环境变量引用，请直接粘贴 API Key" : "直接粘贴供应商 API Key"}"></label>
        ${
          activeTab === "tts"
            ? `
        <label class="field"><span>默认音色（由本渠道控制）</span><input id="channelVoice" maxlength="128"
          value="${escapeHtml((channel.options || {}).voice || "")}"
          placeholder="火山：zh_female_gaolengyujie_uranus_bigtts；Qwen：Cherry；本地：speaker-66"></label>
        <p class="muted" style="grid-column:1/-1">音色由渠道控制：请填写本渠道官方文档中的音色名；speaker-0~173 只适用于本地渠道。</p>`
            : ""
        }</div>
        ${advancedFields}
        <div class="sectionHeader" style="padding-left:0;padding-right:0;margin-top:18px"><div><h3>${escapeHtml(opLabel(roleOp))}模型</h3>
          <p>模型操作固定为 ${escapeHtml(opLabel(roleOp))}，无需勾选。</p></div><button id="addRoleChannelModel" class="secondary" type="button">新增模型</button></div>
        <div id="roleChannelModels" class="modelList"></div><div id="roleModelPager"></div>
        <div class="formActions" style="margin-top:16px"><button id="saveRoleChannel">保存并热重载</button>
          ${channel.channel_id ? '<button id="deleteRoleChannel" class="danger">删除渠道</button>' : ""}
          <div id="roleChannelActionState" class="status"></div></div></div></fieldset>`;
    renderRoleChannelModels();
    byId("addRoleChannelModel").onclick = () => {
      commitVisibleModels();
      selectedRoleChannel.models = selectedRoleChannel.models || [];
      selectedRoleChannel.models.push({
        model_id: "",
        provider_model: "",
        operations: [roleOp],
        capabilities: [],
        default_parameters: {},
      });
      modelPage.page = Math.ceil(
        selectedRoleChannel.models.length / modelPage.pageSize,
      );
      renderRoleChannelModels();
      byId("roleChannelModels")
        .lastElementChild?.querySelector(".modelId")
        ?.focus();
    };
    byId("saveRoleChannel").onclick = async () => {
      const button = byId("saveRoleChannel"),
        actionState = byId("roleChannelActionState");
      let submitted = false;
      try {
        const channelId = byId("chId").value.trim();
        const providerId = byId("providerId").value.trim();
        const adapter = byId("adapter").value.trim();
        if (!channelId || !providerId || !adapter)
          throw new Error("渠道 ID、供应商 ID 和适配器不能为空");
        commitVisibleModels();
        const models = (selectedRoleChannel.models || []).map(
          (model, index) => {
            if (!model.model_id || !model.provider_model)
              throw new Error(`模型 ${index + 1} 的 ID 和供应商模型名不能为空`);
            return model;
          },
        );
        if (!models.length)
          throw new Error("至少需要一个" + opLabel(roleOp) + "模型");
        button.disabled = true;
        actionState.textContent = "正在保存并热重载...";
        const mergedOptions = v3ModelMode
          ? { ...(channel.options || {}) }
          : parseObject("optionsJson", "Options");
        if (activeTab === "tts") {
          const channelVoice = byId("channelVoice").value.trim();
          if (channelVoice) mergedOptions.voice = channelVoice;
          else delete mergedOptions.voice;
        }
        const requestPayload = {
          original_channel_id: channel.channel_id || null,
          channel_id: channelId,
          provider_id: providerId,
          adapter,
          channel_role: activeTab,
          enabled: byId("enabled").checked,
          base_url: byId("baseUrl").value,
          auth_kind: channel.auth_kind || "bearer",
          api_key: byId("apiKey").disabled ? "" : byId("apiKey").value.trim(),
          max_concurrent: Number(byId("maxConcurrent").value || 1),
          headers: v3ModelMode
            ? { ...(channel.headers || {}) }
            : parseObject("headersJson", "Headers"),
          options: mergedOptions,
          models,
        };
        const saved = await api("/api/llm/channels", jsonBody(requestPayload));
        submitted = true;
        const confirmed = await api("/api/llm/channels");
        const savedChannel = (saved.channels || []).find(
          (item) => item.channel_id === channelId,
        );
        const confirmedChannel = (confirmed.channels || []).find(
          (item) => item.channel_id === channelId,
        );
        if (
          !savedChannel ||
          !confirmedChannel ||
          savedChannel.channel_role !== activeTab ||
          confirmedChannel.channel_role !== activeTab ||
          confirmedChannel.enabled !== requestPayload.enabled ||
          confirmedChannel.provider_id !== requestPayload.provider_id ||
          confirmedChannel.adapter !== requestPayload.adapter
        )
          throw new Error("保存校验失败：渠道未按提交内容回读");
        value = confirmed;
        settings = await api(settingsEndpoint);
        selectedRoleChannel =
          value.channels.find((item) => item.channel_id === channelId) || null;
        render();
        byId("roleChannelState").textContent = "渠道已保存、热重载并回读确认";
      } catch (error) {
        const current = byId("roleChannelActionState") || actionState;
        current.textContent =
          (submitted ? "设置已提交，但未能确认最新状态：" : "保存失败：") +
          (error.message || String(error));
      } finally {
        if (byId("saveRoleChannel")) byId("saveRoleChannel").disabled = false;
      }
    };
    const del = byId("deleteRoleChannel");
    if (del)
      del.onclick = async () => {
        if (!confirm("确认删除这个 " + channelNoun + "？")) return;
        let submitted = false;
        try {
          del.disabled = true;
          await api(
            "/api/llm/channels/delete",
            jsonBody({ channel_id: channel.channel_id }),
          );
          submitted = true;
          value = await api("/api/llm/channels");
          if (
            value.channels.some(
              (item) => item.channel_id === channel.channel_id,
            )
          )
            throw new Error("删除校验失败：服务端回读仍存在该渠道");
          settings = await api(settingsEndpoint);
          selectedRoleChannel = null;
          render();
          byId("roleChannelState").textContent = "渠道已删除并回读确认";
        } catch (error) {
          const state = byId("roleChannelActionState");
          if (state)
            state.textContent =
              (submitted ? "删除已提交，但未能确认最新状态：" : "删除失败：") +
              (error.message || String(error));
          if (del.isConnected) del.disabled = false;
        }
      };
  };
  const roleChannelModelHtml = (
    model,
    index,
  ) => `<section class="modelRow" data-model-index="${index}"><header class="modelRowHeader"><strong>模型 ${index + 1}</strong>
      <button class="danger removeRoleChannelModel" type="button">删除</button></header>
    <div class="modelRowBody"><div class="fieldGrid">
      <label class="field"><span>模型 ID</span><input class="modelId" value="${escapeHtml(model.model_id || "")}"
        placeholder="本机路由使用的唯一 ID"></label>
      <label class="field"><span>供应商模型名</span><input class="providerModel" value="${escapeHtml(model.provider_model || "")}"
        placeholder="供应商 API 接收的模型名"></label>
      <label class="field"><span>能力标签 <small>多个标签用 ; 分隔</small></span>
        <input class="modelCaps" value="${escapeHtml((model.capabilities || []).join(";"))}"></label>
      <label class="field"><span>默认参数 JSON</span><textarea class="modelParams">${escapeHtml(
        JSON.stringify(model.default_parameters || {}, null, 2),
      )}</textarea></label>
    </div></div></section>`;
  const renderRoleChannelModels = () => {
    const host = byId("roleChannelModels");
    if (!host) return;
    const models = selectedRoleChannel?.models || [];
    const normalized = normalizePageState(modelPage, models.length);
    const start = (normalized.page - 1) * normalized.pageSize;
    host.innerHTML =
      models
        .slice(start, start + normalized.pageSize)
        .map((model, index) => roleChannelModelHtml(model, start + index))
        .join("") ||
      '<div class="emptyState">该渠道还没有模型，点“新增模型”添加。</div>';
    host.querySelectorAll(".removeRoleChannelModel").forEach(
      (button) =>
        (button.onclick = () => {
          commitVisibleModels();
          const index = Number(button.closest(".modelRow").dataset.modelIndex);
          if (Number.isSafeInteger(index))
            selectedRoleChannel.models.splice(index, 1);
          renderRoleChannelModels();
        }),
    );
    renderPager(
      byId("roleModelPager"),
      modelPage,
      models.length,
      (next) => {
        commitVisibleModels();
        Object.assign(modelPage, next);
        renderRoleChannelModels();
      },
      { label: "模型" },
    );
  };
  const commitVisibleModels = () => {
    const host = byId("roleChannelModels");
    if (!host || !selectedRoleChannel) return;
    const models = selectedRoleChannel.models || [];
    const normalized = normalizePageState(modelPage, models.length);
    const start = (normalized.page - 1) * normalized.pageSize;
    const visible = [...host.querySelectorAll(".modelRow")].map((row) => ({
      model_id: row.querySelector(".modelId").value.trim(),
      provider_model: row.querySelector(".providerModel").value.trim(),
      operations: [roleOperationMap[activeTab]],
      capabilities: row
        .querySelector(".modelCaps")
        .value.split(";")
        .map((item) => item.trim())
        .filter(Boolean),
      default_parameters: JSON.parse(
        row.querySelector(".modelParams").value || "{}",
      ),
    }));
    selectedRoleChannel.models = [
      ...models.slice(0, start),
      ...visible,
      ...models.slice(start + host.querySelectorAll(".modelRow").length),
    ];
  };
  const openRoleNewChannelDialog = () => {
    const templates = (value.templates || []).filter((template) =>
      (providerRoles[template.provider_id] || []).includes(activeTab),
    );
    const host = byId("channelModalHost");
    if (!templates.length) {
      byId("roleChannelState").textContent = "没有可用的渠道默认方案。";
      return;
    }
    host.innerHTML = `<div class="xModalBackdrop"><section class="xModal small" role="dialog" aria-modal="true" aria-labelledby="newChannelTitle">
      <h2 id="newChannelTitle">新增${escapeHtml(rolePages[activeTab].label)}渠道</h2>
      <p class="muted">先选择供应商默认方案，再设置本机唯一的渠道标识。渠道会自动归类为 ${escapeHtml(opLabel(roleOperationMap[activeTab]))}。</p>
      <label>默认方案</label><select id="newChannelTemplate">${templates
        .map(
          (template) => `
        <option value="${escapeHtml(template.provider_id)}">${escapeHtml(template.provider_id)} · ${escapeHtml(template.adapter)}</option>`,
        )
        .join("")}</select>
      <label>渠道标识（ASCII）</label><input id="newChannelName" maxlength="128" pattern="[!-~]{1,128}"
        spellcheck="false" autocapitalize="off" placeholder="例如 volcengine_tts_1">
      <div class="dialogActions"><button id="confirmNewChannel">继续配置</button><button id="cancelNewChannel" class="secondary">取消</button></div>
      <p id="newChannelError" class="dangerText"></p></section></div>`;
    byId("cancelNewChannel").onclick = () => {
      host.innerHTML = "";
    };
    byId("confirmNewChannel").onclick = () => {
      const providerId = byId("newChannelTemplate").value;
      const channelId = byId("newChannelName").value;
      if (!channelIdentifierPattern.test(channelId)) {
        byId("newChannelError").textContent =
          "渠道标识只能使用 1-128 个 ASCII 可见字符，不能包含空格、中文或控制字符。";
        return;
      }
      if (value.channels.some((channel) => channel.channel_id === channelId)) {
        byId("newChannelError").textContent =
          "渠道标识已经存在，请换一个标识。";
        return;
      }
      const template = templates.find(
        (item) => item.provider_id === providerId,
      );
      if (!template) {
        byId("newChannelError").textContent = "选择的默认方案不可用。";
        return;
      }
      selectedRoleChannel = clone(template);
      selectedRoleChannel.channel_id = channelId;
      selectedRoleChannel.channel_role = activeTab;
      selectedRoleChannel.enabled = false;
      selectedRoleChannel.models = [];
      const roleDefaults =
        (roleTemplateDefaults[providerId] || {})[activeTab] || {};
      selectedRoleChannel.options = {
        ...(selectedRoleChannel.options || {}),
        ...roleDefaults,
      };
      const roleBaseUrl = (roleBaseUrls[providerId] || {})[activeTab];
      if (roleBaseUrl) selectedRoleChannel.base_url = roleBaseUrl;
      selectedRoleChannel.api_key_present = false;
      selectedRoleChannel.credential_ref_present = false;
      selectedRoleChannel.credential_ready =
        selectedRoleChannel.auth_kind === "none";
      host.innerHTML = "";
      renderRoleChannelList();
      renderRoleEditor();
    };
    byId("newChannelName").focus();
  };
  render();
}
