let v3View = new URLSearchParams(location.search).get("v3") || "";
const canonicalV3View = (view) =>
  ["persona-work-state", "persona-prompts"].includes(view) ? "persona-main" : view;
v3View = canonicalV3View(v3View);
const v3Routes = {
  "basic-status": "/settings",
  "basic-errors": "/terminal",
  "persona-main": "/hub",
  "persona-work-state": "/hub",
  "persona-runtime": "/hub",
  "persona-prompts": "/hub",
  "model-home": "/channels",
  "model-chat": "/channels",
  "model-vision": "/channels",
  "model-stt": "/channels",
  "model-tts": "/channels",
  "model-embedding": "/channels",
  "model-rerank": "/channels",
  "sequence-home": "/sequence",
  "sequence-details": "/sequence",
  "sequence-canvas": "/sequence",
  "xingshi-overview": "/xingshi",
  "xingshi-canvas": "/xingshi",
  "xingshi-notes": "/xingshi/data",
  "xingshi-memory-formal": "/xingshi/data",
  "xingshi-memory-events": "/xingshi/data",
  "xingshi-cognition-long": "/xingshi/data",
  "xingshi-cognition-week": "/xingshi/data",
  "xingshi-cognition-month": "/xingshi/data",
  "xingshi-cognition-year": "/xingshi/data",
  "xingshi-social-people": "/xingshi/data",
  "xingshi-social-relationships": "/xingshi/data",
  "xingshi-social-permissions": "/xingshi/data",
  "xingshi-social-members": "/xingshi/data",
  "xingshi-social-admins": "/governance",
  "xingshi-social-governance": "/governance",
  "xingshi-social-index": "/xingshi/data",
  "xingshi-temporary": "/xingshi/data",
  "external-framework": "/onebot",
  "qq-connection": "/napcat",
  "qq-reply": "/napcat",
  "qq-routing": "/napcat",
  "qq-diagnostics": "/napcat",
  "automation-system": "/automation",
  "automation-free": "/automation",
};
const v3Sections = {
  basic: {
    label: "基本信息面板",
    defaultView: "basic-status",
    groups: [
      {
        label: "基本信息面板",
        items: [
          ["basic-status", "状态概览", 2],
          ["basic-errors", "运行中断与报错日志", 2],
        ],
      },
    ],
  },
  forge: {
    label: "星核熔炉",
    defaultView: "persona-main",
    groups: [
      {
        label: "人格设置",
        items: [
          ["persona-main", "基础人格", 3],
          ["persona-runtime", "运行参数", 3],
        ],
      },
      {
        label: "模型渠道",
        items: [
          ["model-home", "首页", 3],
          ["model-chat", "对话渠道", 3],
          ["model-vision", "视觉渠道", 3],
          ["model-stt", "语音识别渠道", 3],
          ["model-tts", "语音合成渠道", 3],
          ["model-embedding", "向量渠道", 3],
          ["model-rerank", "重排渠道", 3],
        ],
      },
    ],
  },
  sequence: {
    label: "序轨协议",
    defaultView: "sequence-home",
    groups: [
      {
        label: "序轨协议",
        items: [
          ["sequence-home", "首页", 2],
          ["sequence-details", "工具与能力详情", 2],
          ["sequence-canvas", "序轨协议画布", 2],
        ],
      },
    ],
  },
  xingshi: {
    label: "星识云图",
    defaultView: "xingshi-overview",
    groups: [
      {
        label: "星识云图",
        items: [
          ["xingshi-overview", "结构概览", 2],
          ["xingshi-canvas", "认知流程图", 2],
          ["xingshi-notes", "笔记", 2],
        ],
      },
      {
        label: "记忆库",
        items: [
          ["xingshi-memory-formal", "正式记忆", 3],
          ["xingshi-memory-events", "事件库", 3],
        ],
      },
      {
        label: "认知表",
        items: [
          ["xingshi-cognition-long", "长期认知", 3],
          ["xingshi-cognition-week", "周记", 3],
          ["xingshi-cognition-month", "月记", 3],
          ["xingshi-cognition-year", "年记", 3],
        ],
      },
      {
        label: "社会关系表",
        items: [
          ["xingshi-social-people", "人物与渠道身份", 3],
          ["xingshi-social-relationships", "组织与社会关系", 3],
          ["xingshi-social-permissions", "权限组", 3],
          ["xingshi-social-members", "成员分组", 3],
          ["xingshi-social-admins", "核心管理员", 3],
          ["xingshi-social-governance", "治理待办", 3],
          ["xingshi-social-index", "人物关系身份索引", 3],
        ],
      },
      { label: "临时知识", items: [["xingshi-temporary", "临时知识", 2]] },
    ],
  },
  external: {
    label: "外部渠道",
    defaultView: "external-framework",
    groups: [
      { label: "易辰框架", items: [["external-framework", "易辰框架", 2]] },
      {
        label: "QQ",
        items: [
          ["qq-connection", "连接与账号", 3],
          ["qq-reply", "消息回复规则", 3],
          ["qq-routing", "路由控制", 3],
          ["qq-diagnostics", "运行诊断", 3],
        ],
      },
    ],
  },
  automation: {
    label: "自动任务模块",
    defaultView: "automation-system",
    groups: [
      { label: "系统任务", items: [["automation-system", "系统任务", 2]] },
      { label: "自由计划", items: [["automation-free", "自由计划", 2]] },
    ],
  },
};
if (!v3View) {
  v3View =
    {
      "/": "basic-status",
      "/settings": "basic-status",
      "/trace": "basic-errors",
      "/terminal": "basic-errors",
      "/hub": "persona-main",
      "/channels": "model-home",
      "/sequence": "sequence-home",
      "/xingshi": "xingshi-overview",
      "/xingshi/data": "xingshi-memory-formal",
      "/governance": "xingshi-social-permissions",
      "/napcat": "qq-connection",
      "/onebot": "external-framework",
      "/automation": "automation-system",
    }[path] || "";
}
const v3Category = () => {
  if (v3View.startsWith("basic-")) return "basic";
  if (v3View.startsWith("persona-") || v3View.startsWith("model-"))
    return "forge";
  if (v3View.startsWith("sequence-")) return "sequence";
  if (v3View.startsWith("xingshi-")) return "xingshi";
  if (v3View === "external-framework" || v3View.startsWith("qq-"))
    return "external";
  if (v3View.startsWith("automation-")) return "automation";
  if (["/", "/settings", "/trace", "/terminal", "/hub"].includes(path))
    return "basic";
  if (path === "/channels") return "forge";
  if (path === "/sequence") return "sequence";
  if (path === "/xingshi" || path === "/xingshi/data" || path === "/governance")
    return "xingshi";
  if (path === "/napcat" || path === "/onebot") return "external";
  if (path === "/automation") return "automation";
  return null;
};
const v3Href = (view) => {
  view = canonicalV3View(view);
  const target = v3Routes[view] || "/settings";
  const token =
    embedded && accessToken
      ? "#access_token=" + encodeURIComponent(accessToken)
      : "";
  return target + "?v3=" + encodeURIComponent(view) + token;
};
const goV3 = (view) => {
  location.assign(v3Href(view));
};
const v3TopCategories = [
  "basic",
  "forge",
  "sequence",
  "xingshi",
  "external",
  "automation",
];
function initV3Navigation() {
  if (!v3View) return;
  const nav = document.querySelector("body>header nav");
  if (!nav) return;
  const active = v3Category();
  document.body.classList.add("v3-shell");
  nav.className = "v3TopNav";
  nav.setAttribute("aria-label", "北辰中枢设置分类");
  nav.innerHTML = v3TopCategories
    .map((key) => {
      const section = v3Sections[key];
      return `<a href="${v3Href(section.defaultView)}" class="${active === key ? "active" : ""}">${escapeHtml(section.label)}</a>`;
    })
    .join("");
}
function v3DirectoryMarkup(category) {
  const section = v3Sections[category];
  if (!section) return "";
  return `${section.groups
    .map(
      (group) =>
        `<section class="v3DirectoryGroup">${group.label === section.label || (group.items.length === 1 && group.items[0][1] === group.label) ? "" : `<strong>${escapeHtml(group.label)}</strong>`}${group.items
          .map((item) => {
            const [view, label, depth] = item;
            return `<a href="${v3Href(view)}" class="${v3View === view ? "active " : ""}${depth === 3 ? "depth3" : ""}">${escapeHtml(label)}</a>`;
          })
          .join("")}</section>`,
    )
    .join("")}`;
}
function mountV3PageFrame() {
  if (!v3View) return;
  const category = v3Category();
  const shell = app.firstElementChild;
  if (!category || !shell || shell.classList.contains("v3PageFrame")) return;
  const frame = document.createElement("div");
  frame.className = "v3PageFrame";
  const directory = document.createElement("aside");
  directory.className = "v3Directory";
  directory.setAttribute("aria-label", v3Sections[category].label + "目录");
  const currentItem = v3Sections[category].groups
    .flatMap((group) => group.items)
    .find((item) => item[0] === v3View);
  directory.innerHTML = `<button class="v3DirectoryToggle secondary" type="button" aria-expanded="false"><span>${escapeHtml(currentItem?.[1] || v3Sections[category].label)}</span><span aria-hidden="true">⌄</span></button><div class="v3DirectoryItems">${v3DirectoryMarkup(category)}</div>`;
  directory.querySelector(".v3DirectoryToggle").onclick = (event) => {
    const expanded = directory.classList.toggle("open");
    event.currentTarget.setAttribute("aria-expanded", String(expanded));
  };
  const content = document.createElement("div");
  content.className = "v3PageContent";
  app.replaceChildren(frame);
  content.append(shell);
  frame.append(directory, content);
}
