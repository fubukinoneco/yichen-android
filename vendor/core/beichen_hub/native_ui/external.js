async function loadExternalFrameworkV3() {
  let dirty = false;
  const [profile, settings] = await Promise.all([
    api("/api/framework/profile"),
    api("/api/framework/settings"),
  ]);
  app.innerHTML = `<div class="pageShell">
    <header class="pageIntro"><div><h2>易辰框架</h2></div>${refreshToolbarMarkup()}</header>
    <section class="surface"><header class="sectionHeader"><h3>${escapeHtml(profile.display_name)}</h3></header>
      <div class="sectionBody">
        <label><input id="frameworkRequireTrigger" type="checkbox" ${settings.group_require_trigger ? "checked" : ""}>群聊仅在被 @ 或正则命中时回复</label>
        <label for="frameworkRegex">群聊触发正则</label>
        <textarea id="frameworkRegex" rows="6" maxlength="4111">${escapeHtml(settings.group_regex_triggers.join("\n"))}</textarea>
        <div class="toolbar"><button id="frameworkSave" type="button">保存</button></div>
        <div id="externalFrameworkState" class="status" role="status"></div>
      </div>
    </section>
  </div>`;
  createRefreshController({ refresh: loadExternalFrameworkV3, hasDraft: () => dirty }).bind(app);
  byId("frameworkRequireTrigger").onchange = () => { dirty = true; };
  byId("frameworkRegex").oninput = () => { dirty = true; };
  byId("frameworkSave").onclick = async () => {
    const button = byId("frameworkSave");
    const status = byId("externalFrameworkState");
    button.disabled = true;
    try {
      const candidate = {
        expected_revision: settings.revision,
        group_require_trigger: byId("frameworkRequireTrigger").checked,
        group_regex_triggers: byId("frameworkRegex").value.split("\n").filter((value) => value.trim()),
      };
      const saved = await api("/api/framework/settings", jsonBody(candidate));
      const confirmed = await api("/api/framework/settings");
      if (confirmed.revision !== saved.revision ||
          confirmed.group_require_trigger !== candidate.group_require_trigger ||
          JSON.stringify(confirmed.group_regex_triggers) !== JSON.stringify(candidate.group_regex_triggers)) {
        throw new Error("设置回读不一致，请刷新确认");
      }
      Object.assign(settings, confirmed);
      dirty = false;
      status.textContent = "已保存";
    } catch (error) {
      status.textContent = error.message || "保存失败";
    } finally {
      button.disabled = false;
    }
  };
  mountV3PageFrame();
}
