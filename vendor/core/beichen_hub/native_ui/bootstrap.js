(async () => {
  try {
    initV3Navigation();
    if (!embedded) initFloatingChat();
    document.body.classList.toggle(
      "xingshi-page",
      path === "/xingshi" || path === "/sequence",
    );
    if (v3View === "basic-status") await loadStatusOverview();
    else if (v3View === "basic-errors") await loadErrorLog();
    else if (v3View.startsWith("persona-")) await loadPersonaV3();
    else if (v3View.startsWith("model-")) await loadForgeChannels();
    else if (v3View.startsWith("sequence-")) await loadSequence();
    else if (v3View === "xingshi-overview" || v3View === "xingshi-canvas")
      await loadXingshiV2();
    else if (v3View.startsWith("xingshi-")) await loadXingshiData();
    else if (v3View === "external-framework") await loadExternalFrameworkV3();
    else if (v3View.startsWith("qq-")) await loadQQV3();
    else if (v3View.startsWith("automation-")) await loadAutomation();
    else if (path === "/channels") await loadForgeChannels();
    else if (path === "/chat") await loadChat();
    else if (path === "/trace") await loadSettings("records");
    else if (path === "/terminal") await loadSettings("terminal");
    else if (path === "/hub") await loadPersonaV3();
    else if (path === "/settings" || path === "/")
      await loadSettings("activity");
    else if (path === "/sequence") await loadSequence();
    else if (path === "/automation") await loadAutomation();
    else if (path === "/xingshi") await loadXingshiV2();
    else if (path === "/xingshi/data") await loadXingshiData();
    else if (path === "/governance") await loadGovernance();
    else await loadSettings("status");
    ensureV3RefreshToolbar();
    mountV3PageFrame();
  } catch (error) {
    app.innerHTML =
      '<div class="message error">' + escapeHtml(error.message) + "</div>";
  }
})();
