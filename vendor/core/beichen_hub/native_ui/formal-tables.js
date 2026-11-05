const XINGSHI_VIEW_DATASETS = {
  "xingshi-memory-formal": "formal_memory",
  "xingshi-memory-events": "event_records",
  "xingshi-cognition-long": "cognition_records",
  "xingshi-cognition-week": "weekly_journals",
  "xingshi-cognition-month": "monthly_journals",
  "xingshi-cognition-year": "yearly_journals",
  "xingshi-social-people": "relationship_records",
  "xingshi-social-relationships": "social_organizations",
  "xingshi-social-index": "relationship_account_bindings",
  "xingshi-temporary": "temporary_knowledge",
};

const XINGSHI_TABLE_DEFINITIONS = {
  event_records: {
    title: "事件库",
    id: "record_id",
    create: true,
    sourceRefs: true,
    deleteAction: "delete",
    fields: [
      ["summary", "事件内容", "text"],
      ["occurred_week", "发生周", "text"],
      ["notes", "备注", "text"],
      ["score", "评分", "number"],
    ],
  },
  cognition_records: {
    title: "长期认知",
    id: "cognition_id",
    create: true,
    sourceRefs: true,
    deleteAction: "retire",
    fields: [
      ["content", "认知内容", "text"],
      ["short_summary", "短摘要", "text"],
      ["domain", "领域", "text"],
      ["notes", "备注", "text"],
      ["score", "权重", "number"],
      ["tags", "标签", "json"],
      ["classification_basis", "分类依据", "text"],
      ["action_hint", "行动提示", "text"],
    ],
  },
  temporary_knowledge: {
    title: "临时知识",
    id: "knowledge_id",
    create: true,
    sourceRefs: true,
    deleteAction: "delete",
    fields: [
      ["content", "内容", "text"],
      ["classification_basis", "分类依据", "text"],
      ["notes", "备注", "text"],
      ["tags", "标签", "json"],
    ],
  },
  weekly_journals: {
    title: "周记",
    id: "journal_id",
    create: false,
    deleteAction: "delete",
    fields: [
      ["title", "标题", "text"],
      ["period_start", "开始日期", "text"],
      ["period_end", "结束日期", "text"],
      ["content", "正文", "text"],
    ],
  },
  monthly_journals: {
    title: "月记",
    id: "journal_id",
    create: false,
    deleteAction: "delete",
    fields: [
      ["title", "标题", "text"],
      ["period_start", "开始日期", "text"],
      ["period_end", "结束日期", "text"],
      ["content", "正文", "text"],
      ["last_month_plan_review", "上月计划回顾", "text"],
      ["new_month_plan", "本月计划", "text"],
    ],
  },
  yearly_journals: {
    title: "年记",
    id: "journal_id",
    create: false,
    deleteAction: "delete",
    fields: [
      ["title", "标题", "text"],
      ["period_start", "开始日期", "text"],
      ["period_end", "结束日期", "text"],
      ["content", "正文", "text"],
    ],
  },
  relationship_records: {
    title: "人物与渠道身份",
    id: "person_id",
    create: false,
    sourceRefs: true,
    exactEditor: true,
    fields: [
      ["objective_identity_attributes", "客观身份（姓名等）", "json"],
      ["channel_identities", "渠道身份", "json"],
      ["objective_relationships", "客观关系", "json"],
      ["subjective_relationships", "主观关系", "json"],
      ["subjective_affinity", "主观亲近度", "number"],
      ["knowledge_and_experiences", "共同经历", "json"],
      ["long_term_summary", "长期摘要", "text"],
      ["temporary_notes", "临时备注", "text"],
      ["occurred_week", "发生周", "text"],
      ["person_relationships", "人物有向关系", "json"],
    ],
  },
  social_organizations: {
    title: "组织与社会关系",
    id: "organization_id",
    create: true,
    sourceRefs: true,
    deleteAction: "delete",
    fields: [
      ["organization_kind", "组织类型", "text"],
      ["title", "名称", "text"],
      ["perception", "认知", "text"],
      ["member_notes", "成员备注", "text"],
      ["acquaintance_notes", "交往备注", "text"],
      ["memo", "备忘", "text"],
      ["tags", "标签", "json"],
    ],
  },
  relationship_account_bindings: {
    title: "人物关系身份索引",
    id: "record_id",
    readonly: true,
    fields: [
      ["account_key", "账号键", "text"],
      ["account_value", "账号值", "text"],
      ["person_id", "人物 PID", "text"],
      ["relationship_record_id", "人物记录 ID", "text"],
      ["modified_at", "更新时间", "text"],
    ],
  },
};

function xingshiFieldValue(record, key, type) {
  const value = record?.[key];
  if (type === "json")
    return value === null || value === undefined
      ? ""
      : JSON.stringify(value, null, 2);
  return value === null || value === undefined ? "" : String(value);
}

function xingshiCellClass(key, type) {
  if (type === "number") return "xingshiCell xingshiCellNumber";
  if (["occurred_week", "period_start", "period_end"].includes(key))
    return "xingshiCell xingshiCellShort";
  return "xingshiCell xingshiCellLong";
}

function renderXingshiScalarField(record, key, type) {
  const value = xingshiFieldValue(record, key, type),
    attributes = `data-field="${escapeHtml(key)}" aria-label="${escapeHtml(key)}"`;
  if (type === "number")
    return `<input ${attributes} type="number" step="any" value="${escapeHtml(value)}">`;
  if (["occurred_week", "period_start", "period_end"].includes(key))
    return `<input ${attributes} type="text" value="${escapeHtml(value)}">`;
  return `<textarea ${attributes}>${escapeHtml(value)}</textarea>`;
}

function readXingshiCell(row, key, type) {
  if (BeichenTableFields.kind(key)) return BeichenTableFields.read(row, key);
  const input = row.querySelector(`[data-field="${key}"]`);
  const text = input.value;
  if (type === "number") return text.trim() === "" ? null : Number(text);
  return text;
}

async function runXingshiPreservingSave({
  savedRow,
  captureOtherDrafts,
  commit,
  refreshAndRestore,
}) {
  const otherDrafts = captureOtherDrafts(savedRow);
  const result = await commit();
  await refreshAndRestore(otherDrafts);
  return result;
}

function renderXingshiDataHostRequired(title) {
  app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>${escapeHtml(title)}</h2></div></header><section class="surface"><div class="sectionBody"><div class="xingshiDataUnavailable"><strong>需要易辰桌面</strong><div>请在已登录的易辰桌面中打开此页面。</div></div></div></section></div>`;
  mountV3PageFrame();
}

function requestProtectedSave(title, { warning = "", confirmLabel = "确认保存", initialReason = "", includeReason = true, includeActor = false, initialActorPersonId = "" } = {}) {
  return new Promise((resolve, reject) => {
    const host = document.createElement("div");
    host.innerHTML = `<dialog class="xModal small" aria-label="${escapeHtml(title)}"><h3>${escapeHtml(title)}</h3>${warning ? `<p role="note">${escapeHtml(warning)}</p>` : ""}${includeActor ? `<label>当前核心管理员人物 ID<input data-save-actor autocomplete="off" value="${escapeHtml(initialActorPersonId)}"></label>` : ""}${includeReason ? `<label>保存原因<textarea data-save-reason maxlength="512">${escapeHtml(initialReason)}</textarea></label>` : ""}<label>当前核心管理员密码<input data-save-password type="password" autocomplete="current-password"></label><div class="dialogActions"><button data-save-confirm>${escapeHtml(confirmLabel)}</button><button data-save-cancel class="secondary">取消</button></div><div data-save-state class="status"></div></dialog>`;
    document.body.append(host);
    const dialog = host.firstElementChild;
    const close = () => {
      dialog.querySelector("[data-save-password]").value = "";
      dialog.close();
      host.remove();
    };
    dialog.querySelector("[data-save-cancel]").onclick = () => {
      close();
      reject(new Error("save_cancelled"));
    };
    dialog.oncancel = (event) => {
      event.preventDefault();
      close();
      reject(new Error("save_cancelled"));
    };
    dialog.querySelector("[data-save-confirm]").onclick = () => {
      const reason = includeReason ? dialog.querySelector("[data-save-reason]").value.trim() : `用户在星识云图界面${title}`,
        password = dialog.querySelector("[data-save-password]").value,
        actorPersonId = includeActor ? dialog.querySelector("[data-save-actor]").value.trim() : "";
      if (includeActor && !actorPersonId) {
        dialog.querySelector("[data-save-state]").textContent = "请填写当前核心管理员人物 ID。";
        dialog.querySelector("[data-save-actor]").focus();
        return;
      }
      if (!reason || !password) {
        dialog.querySelector("[data-save-state]").textContent =
          includeReason ? "请填写保存原因和密码。" : "请填写密码。";
        return;
      }
      close();
      resolve(includeActor ? { reason, password, actorPersonId } : { reason, password });
    };
    dialog.showModal();
    dialog.querySelector(includeReason ? "[data-save-reason]" : "[data-save-password]").focus();
  });
}

async function queryXingshiPageAdaptive(dataset, page, queryText = null) {
  const anchorOffset = (page.page - 1) * page.pageSize;
  let adjustmentNotice = "";
  for (;;) {
    try {
      const result = await xingshiFormalHostRequest("business_query", {
        dataset,
        query_text: queryText,
        limit: page.pageSize,
        offset: (page.page - 1) * page.pageSize,
        max_output_bytes: 40000,
      });
      if (
        !result ||
        result.dataset !== dataset ||
        !Array.isArray(result.records) ||
        !Number.isSafeInteger(result.total) ||
        result.page_complete !== true
      )
        throw new Error("星识分页读取合同无效");
      return { result, adjustmentNotice };
    } catch (error) {
      const code = String(error?.message || error);
      if (
        !code.includes("business_page_exceeds_output_budget") ||
        page.pageSize <= PAGE_SIZE_OPTIONS[0]
      )
        throw error;
      const smallerSizes = PAGE_SIZE_OPTIONS.filter(
        (size) => size < page.pageSize,
      );
      const smaller = smallerSizes[smallerSizes.length - 1];
      if (!smaller) throw error;
      page.pageSize = smaller;
      page.page = Math.floor(anchorOffset / smaller) + 1;
      adjustmentNotice = `记录较长，已调整每页条数为 ${smaller}；仍从原页面位置显示。`;
    }
  }
}

async function hydrateXingshiEditableRecords(dataset, records) {
  const hydrated = [];
  for (let index = 0; index < records.length; index += 4) {
    const batch = records.slice(index, index + 4);
    const exactBatch = await Promise.all(
      batch.map(async (preview) => {
        const recordId = String(preview.record_id || ""),
          modifiedAt = String(preview.modified_at || "");
        if (!recordId || !modifiedAt)
          throw new Error("可编辑记录缺少精确回读定位，已拒绝显示编辑控件");
        const exact = await readXingshiBusinessRecord(
          dataset,
          recordId,
          modifiedAt,
        );
        return {
          ...exact,
          record_id: exact.record_id || recordId,
          modified_at: exact.modified_at || modifiedAt,
        };
      }),
    );
    hydrated.push(...exactBatch);
  }
  return hydrated;
}

async function loadXingshiNotebook() {
  if (!embedded || window.parent === window)
    return renderXingshiDataHostRequired("笔记");
  let value = await beichenSettingsHostRequest("notebook_read", {}),
    source = "",
    dirty = false;
  source = value.prompt?.source || "configuration";
  const captureOtherDrafts = (savedRow) =>
    [...app.querySelectorAll("tr[data-field-key][data-dirty='true']")]
      .filter((row) => row !== savedRow)
      .map((row) => ({
        fieldKey: row.dataset.fieldKey,
        content: row.querySelector("[data-note-content]").value,
        reason: row.querySelector("[data-note-reason]").value,
      }));
  const restoreDrafts = (drafts) => {
    for (const draft of drafts) {
      const row = [...app.querySelectorAll("tr[data-field-key]")].find(
        (candidate) => candidate.dataset.fieldKey === draft.fieldKey,
      );
      if (!row) continue;
      row.querySelector("[data-note-content]").value = draft.content;
      row.querySelector("[data-note-reason]").value = draft.reason;
      row.dataset.dirty = "true";
    }
    dirty = drafts.length > 0;
  };
  const render = () => {
    const rows = value.rows || [],
      prompt = value.prompt || {};
    app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>笔记</h2><p>主动笔记直接编辑，保存时逐次密码验证。</p></div>${refreshToolbarMarkup()}</header>
      <section class="surface"><header class="sectionHeader"><h3>主动笔记</h3></header><div class="sectionBody"><div class="tableScroll"><table class="v3Table v3EditableTable"><thead><tr><th>字段</th><th>内容</th><th>情绪原因</th><th>修改时间</th><th></th></tr></thead><tbody>${rows.map((row) => `<tr data-field-key="${escapeHtml(row.field_key)}" data-revision="${escapeHtml(row.revision)}"><td><strong>${escapeHtml(row.display_name)}</strong><div class="mini">${escapeHtml(row.guidance || "")}</div></td><td><textarea data-note-content>${escapeHtml(row.content || "")}</textarea></td><td><textarea data-note-reason ${row.field_key === "emotion_calibration" ? "" : "disabled"}>${escapeHtml(row.reason || "")}</textarea></td><td>${escapeHtml(row.modified_at || "-")}</td><td><button data-note-save>保存</button><div class="status" data-note-state></div></td></tr>`).join("")}</tbody></table></div></div></section>
      <section class="surface"><header class="sectionHeader"><div><h3>实际提示词</h3><p>${escapeHtml(prompt.created_at || "未记录")}</p></div><label>来源 <select id="notebookPromptSource"><option value="latest">最近实际调用</option><option value="configuration">当前配置投影</option></select></label></header><div class="sectionBody"><textarea class="settingsLargeText" readonly>${escapeHtml(prompt.content || "")}</textarea><div class="summaryGrid"><div class="summaryItem"><span>Token 预估</span><strong>${escapeHtml(prompt.token_estimate ?? 0)}</strong></div><div class="summaryItem"><span>口径</span><strong>${escapeHtml(prompt.token_estimate_kind || "未报告")}</strong></div><div class="summaryItem"><span>包含工具 Schema</span><strong>${prompt.includes_tool_schemas ? "是" : "否"}</strong></div></div></div></section><div id="notebookPageState" class="status"></div></div>`;
    byId("notebookPromptSource").value = source;
    byId("notebookPromptSource").onchange = async (event) => {
      const desired = event.target.value;
      if (dirty) {
        event.target.value = source;
        event.target.closest("header").querySelector("p").textContent =
          "存在未保存笔记，不能切换提示词来源";
        return;
      }
      try {
        const prompt = await beichenSettingsHostRequest("prompt_read", {
          section: "notebook",
          source: desired,
          work_mode_id: 1,
        });
        source = desired;
        value = { ...value, prompt };
        render();
      } catch (error) {
        event.target.value = source;
        byId("notebookPageState").textContent =
          "提示词读取失败：" + (error.message || String(error));
      }
    };
    app
      .querySelectorAll("[data-note-content],[data-note-reason]")
      .forEach((input) =>
        input.addEventListener("input", () => {
          input.closest("tr").dataset.dirty = "true";
          dirty = true;
        }),
      );
    app.querySelectorAll("[data-note-save]").forEach(
      (button) =>
        (button.onclick = async () => {
          const row = button.closest("tr"),
            state = row.querySelector("[data-note-state]");
          let submitted = false;
          try {
            const { password } = await requestProtectedSave("保存主动笔记", { includeReason: false });
            button.disabled = true;
            state.textContent = "正在保存并回读...";
            const content = row.querySelector("[data-note-content]").value,
              reason = row.querySelector("[data-note-reason]").disabled
                ? null
                : row.querySelector("[data-note-reason]").value || null;
            await runXingshiPreservingSave({
              savedRow: row,
              captureOtherDrafts,
              commit: async () => {
                const saved = await beichenSettingsHostRequest(
                  "notebook_save",
                  {
                    field_key: row.dataset.fieldKey,
                    content,
                    reason,
                    expected_revision: Number(row.dataset.revision),
                    password,
                  },
                );
                submitted = true;
                const confirmed = saved.result || saved;
                const actual = (confirmed.rows || []).find(
                  (item) => item.field_key === row.dataset.fieldKey,
                );
                if (
                  !actual ||
                  actual.content !== content ||
                  Number(actual.revision) <= Number(row.dataset.revision)
                )
                  throw new Error("保存校验失败：主动笔记未按提交内容回读");
                return saved;
              },
              refreshAndRestore: async (otherDrafts) => {
                value = await beichenSettingsHostRequest("notebook_read", {});
                render();
                restoreDrafts(otherDrafts);
              },
            });
            byId("notebookPageState").textContent = "主动笔记已保存并回读确认";
          } catch (error) {
            if (error.message !== "save_cancelled")
              state.textContent =
                (submitted
                  ? "设置已提交，但未能确认最新状态："
                  : "保存失败：") + (error.message || String(error));
          } finally {
            if (button.isConnected) button.disabled = false;
          }
        }),
    );
    createRefreshController({
      refresh: async () => {
        value = await beichenSettingsHostRequest("notebook_read", {});
        source = value.prompt?.source || "configuration";
        render();
      },
      hasDraft: () => dirty,
    }).bind(app);
    mountV3PageFrame();
  };
  render();
}

async function loadXingshiData() {
  if (v3View === "xingshi-notes") return loadXingshiNotebook();
  if (
    [
      "xingshi-social-permissions",
      "xingshi-social-members",
      "xingshi-social-admins",
      "xingshi-social-governance",
    ].includes(v3View)
  )
    return loadGovernance();
  const dataset =
    XINGSHI_VIEW_DATASETS[v3View] ||
    new URLSearchParams(location.search).get("dataset") ||
    "formal_memory";
  if (!embedded || window.parent === window)
    return renderXingshiDataHostRequired(
      dataset === "formal_memory"
        ? "正式记忆"
        : XINGSHI_TABLE_DEFINITIONS[dataset]?.title || "星识数据",
    );
  if (dataset === "formal_memory") return loadFormalMemoryTable();
  const definition = XINGSHI_TABLE_DEFINITIONS[dataset];
  if (!definition) throw new Error("当前星识表没有正式页面合同：" + dataset);
  const page = { page: 1, pageSize: DEFAULT_PAGE_SIZE };
  let query = "",
    current = null,
    dirty = false,
    pageNotice = "";
  const captureOtherDrafts = (savedRow) =>
    [...app.querySelectorAll("#xingshiTableRows tr[data-dirty='true']")]
      .filter((row) => row !== savedRow)
      .map((row) => {
        const record = {
          record_id: row.dataset.businessRecordId,
          modified_at: row.dataset.modifiedAt,
          source_refs: row.querySelector("[data-source-refs]")
            ? row
                .querySelector("[data-source-refs]")
                .value.split(/\r?\n/)
                .map((item) => item.trim())
                .filter(Boolean)
            : [],
        };
        record[definition.id] = row.dataset.recordId;
        for (const [key] of definition.fields) {
          const input = row.querySelector(`[data-field="${key}"]`);
          record[key] = input
            ? input.value
            : BeichenTableFields.read(row, key);
        }
        return { record, isNew: row.dataset.newRecord === "true" };
      });
  const bindRecordRow = (row) => {
    const save = row.querySelector("[data-record-save]");
    if (save)
      save.onclick = () =>
        saveRow(row, row.dataset.newRecord === "true" ? "create" : "update");
    const detail = row.querySelector("[data-record-detail]");
    if (detail) detail.onclick = () => openRelationshipEditor(row);
    const remove = row.querySelector("[data-record-delete]");
    if (remove) remove.onclick = () => saveRow(row, definition.deleteAction);
  };
  const restoreDrafts = (drafts) => {
    for (const draft of drafts) {
      let row = draft.isNew
        ? null
        : [...app.querySelectorAll("#xingshiTableRows tr")].find(
            (candidate) =>
              candidate.dataset.businessRecordId === draft.record.record_id,
          );
      const markup = renderXingshiRecordRow(
        definition,
        draft.record,
        "draft",
        draft.isNew,
      );
      if (row) {
        row.insertAdjacentHTML("afterend", markup);
        const replacement = row.nextElementSibling;
        row.remove();
        row = replacement;
      } else {
        byId("xingshiTableRows").insertAdjacentHTML("beforeend", markup);
        row = byId("xingshiTableRows").lastElementChild;
      }
      row.dataset.dirty = "true";
      bindRecordRow(row);
    }
    dirty = drafts.length > 0;
  };
  const read = async (preservedDrafts = []) => {
    if (!embedded) throw new Error("正式星识表仅可在易辰桌面身份桥中读取");
    const pageResult = await queryXingshiPageAdaptive(
      dataset,
      page,
      query || null,
    );
    const records = definition.readonly
      ? pageResult.result.records
      : await hydrateXingshiEditableRecords(
          dataset,
          pageResult.result.records,
        );
    current = { ...pageResult.result, records };
    pageNotice = pageResult.adjustmentNotice;
    render();
    restoreDrafts(preservedDrafts);
  };
  const render = () => {
    dirty = false;
    const rows = current.records || [],
      fields = definition.fields;
    app.innerHTML = `<div class="pageShell"><header class="pageIntro"><div><h2>${escapeHtml(definition.title)}</h2><p>${definition.readonly ? "自动索引只读表；修改请回到人物主记录。" : "表格内直接编辑，保存时逐次密码验证。"}</p></div>${refreshToolbarMarkup()}</header>
      <section class="surface"><header class="sectionHeader"><label class="field"><span>检索</span><input id="xingshiTableSearch" type="search" value="${escapeHtml(query)}"></label>${definition.create ? '<button id="xingshiAddRecord" class="secondary">新增行</button>' : ""}</header><div class="sectionBody"><div class="tableScroll"><table class="v3Table v3EditableTable"><thead><tr><th>记录</th>${fields.map(([, label]) => `<th>${escapeHtml(label)}</th>`).join("")}${definition.sourceRefs && !definition.exactEditor ? "<th>来源记忆</th>" : ""}<th>修改时间</th><th></th></tr></thead><tbody id="xingshiTableRows">${rows.map((record, index) => renderXingshiRecordRow(definition, record, index)).join("") || `<tr><td colspan="${fields.length + (definition.sourceRefs && !definition.exactEditor ? 4 : 3)}">当前页没有记录。</td></tr>`}</tbody></table></div><div id="xingshiTablePager"></div><div id="xingshiTableEditor"></div><div id="xingshiTableState" class="status">${escapeHtml(pageNotice)}</div></div></section></div>`;
    byId("xingshiTableSearch").onchange = (event) => {
      if (dirty) {
        event.target.value = query;
        byId("xingshiTableState").textContent =
          "请先保存或刷新页面放弃当前页修改";
        return;
      }
      query = event.target.value.trim();
      page.page = 1;
      read();
    };
    byId("xingshiTableRows").addEventListener("input", (event) => {
      const row = event.target.closest("tr[data-business-record-id]");
      if (row) row.dataset.dirty = "true";
      dirty = true;
    });
    BeichenTableFields.bind(byId("xingshiTableRows"));
    app.querySelectorAll("#xingshiTableRows tr").forEach(bindRecordRow);
    if (byId("xingshiAddRecord"))
      byId("xingshiAddRecord").onclick = () => {
        const empty = Object.fromEntries(
          fields.map(([key, , type]) => [key, type === "json" ? [] : ""]),
        );
        byId("xingshiTableRows").insertAdjacentHTML(
          "beforeend",
          renderXingshiRecordRow(definition, empty, "new", true),
        );
        const row = byId("xingshiTableRows").lastElementChild;
        bindRecordRow(row);
        row.dataset.dirty = "true";
        dirty = true;
      };
    renderPager(
      byId("xingshiTablePager"),
      page,
      current.total,
      (next) => {
        if (dirty) throw new Error("请先保存或放弃当前页修改");
        Object.assign(page, next);
        return read();
      },
      { label: "记录" },
    );
    createRefreshController({ refresh: read, hasDraft: () => dirty }).bind(app);
    mountV3PageFrame();
  };
  const openRelationshipEditor = async (row) => {
    const host = byId("xingshiTableEditor");
    host.innerHTML = '<div class="status">正在读取完整人物记录...</div>';
    try {
      const exact = await readXingshiBusinessRecord(
        dataset,
        row.dataset.businessRecordId,
        row.dataset.modifiedAt,
      );
      const sourceRefs = Array.isArray(exact.source_refs)
        ? exact.source_refs
        : [];
      host.innerHTML = `<section class="settingsFormGroup" data-relationship-exact><header><div><h3>${escapeHtml(exact.person_id || row.dataset.recordId)}</h3><p>完整人物记录</p></div><button data-relationship-close class="secondary">关闭</button></header>${BeichenTableFields.renderRelationshipEditor(exact)}<div class="settingsFieldGrid"><label class="settingsField"><span>主观亲近度</span><input data-relationship-scalar="subjective_affinity" type="number" value="${escapeHtml(exact.subjective_affinity ?? "")}"></label><label class="settingsField"><span>发生周</span><input data-relationship-scalar="occurred_week" value="${escapeHtml(exact.occurred_week || "")}"></label><label class="settingsField"><span>长期摘要</span><textarea data-relationship-scalar="long_term_summary">${escapeHtml(exact.long_term_summary || "")}</textarea></label><label class="settingsField"><span>临时备注</span><textarea data-relationship-scalar="temporary_notes">${escapeHtml(exact.temporary_notes || "")}</textarea></label><label class="settingsField"><span>来源记忆（每行一项）</span><textarea data-relationship-source-refs>${escapeHtml(sourceRefs.join("\n"))}</textarea></label></div><div class="dialogActions"><button data-relationship-save>保存人物记录</button><div data-relationship-state class="status"></div></div></section>`;
      const editor = host.querySelector("[data-relationship-exact]");
      BeichenTableFields.bind(editor);
      editor.addEventListener("input", () => {
        dirty = true;
      });
      editor.querySelector("[data-relationship-close]").onclick = () => {
        if (dirty) {
          editor.querySelector("[data-relationship-state]").textContent =
            "请先保存或刷新页面放弃修改";
          return;
        }
        host.innerHTML = "";
      };
      editor.querySelector("[data-relationship-save]").onclick = () =>
        saveRelationshipEditor(editor, exact, row.dataset.businessRecordId);
    } catch (error) {
      host.innerHTML = `<div class="status bad">${escapeHtml(error.message || String(error))}</div>`;
    }
  };
  const saveRelationshipEditor = async (editor, exact, businessRecordId) => {
    const state = editor.querySelector("[data-relationship-state]");
    let submitted = false;
    try {
      const { reason, password } = await requestProtectedSave("保存人物记录", { includeReason: false });
      const payload = BeichenTableFields.readRelationshipEditor(editor);
      editor.querySelectorAll("[data-relationship-scalar]").forEach((input) => {
        const key = input.dataset.relationshipScalar,
          value = input.value;
        payload[key] =
          key === "subjective_affinity"
            ? value.trim() === ""
              ? null
              : Number(value)
            : value;
      });
      const source_refs = editor
        .querySelector("[data-relationship-source-refs]")
        .value.split(/\r?\n/)
        .map((item) => item.trim())
        .filter(Boolean);
      state.textContent = "正在验证、保存并回读...";
      const result = await xingshiFormalHostRequest("business_save", {
        mutation_id: crypto.randomUUID(),
        password,
        mutation: {
          dataset,
          action: "update",
          record_id: null,
          person_id: exact.person_id,
          expected_modified_at: exact.modified_at,
          payload,
          reason,
          source_refs,
        },
      });
      submitted = true;
      if (
        !result?.receipt ||
        result.receipt.dataset !== dataset ||
        result.receipt.action !== "update" ||
        !result.readback
      )
        throw new Error("保存回执与人物记录不匹配");
      const confirmed = await readXingshiBusinessRecord(
        dataset,
        result.readback.record_id || businessRecordId,
        result.readback.modified_at,
      );
      for (const [key, value] of Object.entries(payload)) {
        if (key === "channel_identities") continue;
        if (
          JSON.stringify(confirmed[key] ?? null) !==
          JSON.stringify(value ?? null)
        )
          throw new Error("保存校验失败：字段 " + key + " 未按提交内容回读");
      }
      dirty = false;
      await read();
      byId("xingshiTableState").textContent = "人物记录已保存并回读确认";
    } catch (error) {
      state.textContent =
        (submitted ? "设置已提交，但未能确认最新状态：" : "保存失败：") +
        (error.message || String(error));
    }
  };
  const saveRow = async (row, action) => {
    const state = byId("xingshiTableState");
    let submitted = false;
    try {
      const { reason, password } = await requestProtectedSave(
        action === "update" ? "保存记录" : "确认" + action,
        { includeReason: false },
      );
      const payload = ["delete", "retire"].includes(action)
        ? null
        : Object.fromEntries(
            definition.fields
              .map(([key, , type]) => [key, readXingshiCell(row, key, type)])
              .filter(([, value]) => value !== null),
          );
      const source_refs = definition.sourceRefs
        ? row
            .querySelector("[data-source-refs]")
            .value.split(/\r?\n/)
            .map((item) => item.trim())
            .filter(Boolean)
        : [];
      const create = action === "create",
        relationship = dataset === "relationship_records";
      const recordId = create
        ? null
        : String(row.dataset.recordId || "") || null;
      const mutation = {
        dataset,
        action,
        record_id: relationship ? null : recordId,
        person_id: relationship ? recordId : null,
        expected_modified_at: create
          ? null
          : String(row.dataset.modifiedAt || "") || null,
        payload,
        reason,
        source_refs,
      };
      state.textContent = "正在验证、保存并回读...";
      const result = await runXingshiPreservingSave({
        savedRow: row,
        captureOtherDrafts,
        commit: async () => {
          const saved = await xingshiFormalHostRequest("business_save", {
            mutation_id: crypto.randomUUID(),
            password,
            mutation,
          });
          submitted = true;
          if (
            !saved?.receipt ||
            saved.receipt.dataset !== dataset ||
            saved.receipt.action !== action
          )
            throw new Error("保存回执与提交候选不匹配");
          if (["delete", "retire"].includes(action)) {
            if (saved.readback !== null)
              throw new Error("删除回执仍包含当前记录，未确认生效");
          } else {
            const readback = saved.readback;
            if (
              !readback ||
              readback.dataset !== dataset ||
              !readback.record_id ||
              !readback.modified_at
            )
              throw new Error("保存结果缺少精确回读定位");
            const exact = await readXingshiBusinessRecord(
              dataset,
              readback.record_id,
              readback.modified_at,
            );
            for (const [key, value] of Object.entries(payload || {})) {
              if (
                dataset === "relationship_records" &&
                key === "channel_identities"
              )
                continue;
              if (
                JSON.stringify(exact[key] ?? null) !==
                JSON.stringify(value ?? null)
              )
                throw new Error(
                  "保存校验失败：字段 " + key + " 未按提交内容回读",
                );
            }
          }
          return saved;
        },
        refreshAndRestore: (otherDrafts) => read(otherDrafts),
      });
      byId("xingshiTableState").textContent =
        "已保存并回读确认 · " + result.receipt.disposition;
    } catch (error) {
      if (error.message !== "save_cancelled") {
        const current = byId("xingshiTableState") || state;
        current.textContent =
          (submitted ? "设置已提交，但未能确认最新状态：" : "保存失败：") +
          (error.message || String(error));
      }
    }
  };
  await read();
}

async function readXingshiBusinessRecord(dataset, recordId, modifiedAt) {
  let byteOffset = 0,
    text = "";
  for (let part = 0; part < 64; part++) {
    const chunk = await xingshiFormalHostRequest("business_get", {
      dataset,
      record_id: recordId,
      modified_at: modifiedAt,
      byte_offset: byteOffset,
      max_output_bytes: 32768,
    });
    if (
      !chunk ||
      chunk.dataset !== dataset ||
      chunk.record_id !== recordId ||
      chunk.modified_at !== modifiedAt ||
      typeof chunk.chunk_text !== "string"
    )
      throw new Error("精确回读合同无效");
    text += chunk.chunk_text;
    if (chunk.next_offset === null) return JSON.parse(text);
    if (
      !Number.isSafeInteger(chunk.next_offset) ||
      chunk.next_offset <= byteOffset
    )
      throw new Error("精确回读游标无效");
    byteOffset = chunk.next_offset;
  }
  throw new Error("精确回读超过允许分段数");
}

function renderXingshiReadonlyRecordValue(key, value) {
  return key === "channel_identities"
    ? BeichenTableFields.renderChannels(value)
    : BeichenTableFields.renderReadonly(value);
}

function renderXingshiRecordRow(definition, record, index, isNew = false) {
  const id = isNew
    ? ""
    : String(
        record[definition.id] || record.record_id || record.person_id || "",
      );
  const rawSourceRefs = record.source_refs || record.source_refs_json || [];
  const sourceRefs = Array.isArray(rawSourceRefs) ? rawSourceRefs : [];
  return `<tr data-record-id="${escapeHtml(id)}" data-business-record-id="${escapeHtml(record.record_id || id)}" data-modified-at="${escapeHtml(record.modified_at || "")}" data-new-record="${isNew ? "true" : "false"}"><td><strong>${escapeHtml(id || "保存后生成")}</strong><div class="mini">${escapeHtml(record.created_at || "")}</div></td>${definition.fields.map(([key, label, type]) => `<td class="${xingshiCellClass(key, type)}">${definition.exactEditor || definition.readonly ? renderXingshiReadonlyRecordValue(key, record[key]) : BeichenTableFields.kind(key) ? BeichenTableFields.render(key, record[key], { label }) : renderXingshiScalarField(record, key, type)}</td>`).join("")}${definition.sourceRefs && !definition.exactEditor ? `<td><textarea data-source-refs aria-label="来源记忆，每行一项">${escapeHtml(sourceRefs.join("\n"))}</textarea></td>` : ""}<td>${escapeHtml(record.modified_at || "-")}</td><td>${definition.readonly ? '<span class="statusPill">自动索引</span>' : definition.exactEditor ? "<button data-record-detail>查看与修改</button>" : `<button data-record-save>${isNew ? "新增" : "保存"}</button>${definition.deleteAction && !isNew ? `<button data-record-delete class="danger">${definition.deleteAction === "retire" ? "退役" : "删除"}</button>` : ""}`}</td></tr>`;
}
