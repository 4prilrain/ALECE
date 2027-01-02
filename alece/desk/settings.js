"use strict";
// The current model is private to Settings. Only the working style has a chat shortcut.
const styles = {
  teach: {
    name: "教学模式",
    icon: "learn",
    brief: "一步步看懂电路",
    detail: "用示范电路讲清接法、计算和术语，边设计边验证。",
    heading: "我们一起拆解这块板。",
    lead: "从看得见的现象出发，再看信号怎么走、数值怎么算。",
  },
  standard: {
    name: "常规模式",
    icon: "conversation",
    brief: "用日常语言描述想法",
    detail: "用日常语言说出想法。默认生成原理图和 PCB，可在「实验性功能」中添加外壳或固件。",
    heading: "你想让它帮你做什么？",
    lead: "说说你在什么情况下，希望发生什么。不用先选芯片，也不用知道怎么接线。",
  },
  pro: {
    name: "专业模式",
    icon: "scope",
    brief: "工程约束与外部工具 · 更多 Token",
    detail: "核对接口与电气约束，可调用 FreeCAD。详细分析会消耗更多 Token。",
    heading: "这块板要满足哪些约束？",
    lead: "可以直接给出接口、信号方向、供电和尺寸要求。打开已核对的工程后可导出机械模型。",
  },
  super: {
    name: "超能模式",
    icon: "bolt",
    brief: "一句话生成硬件！",
    detail: "一句话生成硬件！自主规划、纠偏和复核。授权后可自动绘制新副本。",
    heading: "一句话生成硬件！",
    lead: "说出目标和不能改变的条件。可自行决定的细节交给我，遇到关键缺口会停下来说明。",
  },
};
// Workbench navigation and preference labels. Engineering records stay in their original language.
const tr = (zh, en) => (document.documentElement.lang === "en" ? en : zh);
const englishStyles = {
  teach: [
    "Teaching",
    "Learn as you build",
    "Explore a worked example, step by step, with calculations and terms explained.",
    "Let's take this board apart.",
    "Start with what you can observe. Then follow the signal and the calculations.",
  ],
  standard: [
    "Standard",
    "Describe the result in plain language",
    "Start with schematics and a PCB. Add an enclosure or firmware in Experimental features.",
    "What should your board do?",
    "Describe what should happen and when. No need to choose a chip or work out the wiring.",
  ],
  pro: [
    "Professional",
    "Engineering constraints and tools",
    "Specify interfaces, electrical limits and dimensions. More analysis can use more tokens.",
    "What are the design constraints?",
    "Specify signals, power and dimensions. Export a mechanical envelope from a checked board.",
  ],
  super: [
    "Super",
    "From a sentence to hardware",
    "Plan and review autonomously. A one-time confirmation can authorize a new drawing.",
    "From a sentence to hardware.",
    "Describe the goal and any non-negotiable requirements. I'll handle reversible choices.",
  ],
};
const styleFor = (key) => {
  const style = styles[key];
  if (document.documentElement.lang !== "en") return style;
  const [name, brief, detail, heading, lead] = englishStyles[key];
  return { ...style, name, brief, detail, heading, lead };
};
function applyGeneral(general) {
  document.documentElement.lang = general.language;
  document.documentElement.dataset.text = general.text;
  const labels = {
    ".topbar [data-act=library]": ["工程侧栏", "Projects"],
    ".topbar [data-act=assistant]": ["设计助手", "Assistant"],
    ".topbar [data-act=settings]": ["工作台设置", "Settings"],
    "#directory": ["打开工程目录", "Open project folder"],
    "#library [data-act=refresh]": ["重新读取版本列表", "Refresh versions"],
    "#library [data-act=library]": ["收起侧栏", "Close sidebar"],
    "[data-act=reset]": ["清空本版临时对话", "Clear this conversation"],
    ".agent-head [data-act=assistant]": ["收起助手", "Hide assistant"],
    "#openPcbReview": ["首板核对 · 导入 PCB、核对资料包或检查当前版本", "Inspect a PCB or verify packages"],
    "#compose [data-act=tools]": ["查看本地指令", "Local commands"],
  };
  for (const [selector, pair] of Object.entries(labels)) {
    const el = $(selector);
    el.title = tr(...pair);
    el.setAttribute("aria-label", el.title);
  }
  $("#directory span").textContent = tr("工程目录", "Project folder");
  $(".sidebar-head strong").textContent = tr("工程", "Projects");
  $(".new").innerHTML = ic("plus") + tr("新建工程", "New project");
  $("#autoPermit label").lastChild.textContent = tr(
    "仅本次：通过检查后自动绘制新副本",
    "Once: draw a new copy after checks",
  );
  $("#words").setAttribute("aria-label", tr("设计需求", "Design request"));
  $("#modeList").setAttribute("aria-label", tr("选择工作模式", "Work mode"));
}
let workMode = "standard",
  modeId = "standard";
const policy = () => env.settings.options.modes[modeId];
const allowed = (key) => policy().permissions[key];
function loadPreferences(prefs) {
  env.settings = prefs;
  Object.assign(env, prefs.available);
  applyGeneral(prefs.options.general);
  for (const id of Object.keys(env.providers)) names[id] ??= id;
  for (const item of prefs.profiles) names[item.id] = item.label;
  modeId = prefs.mode;
  workMode = policy().base;
  const id = Object.hasOwn(prefs, "selected") ? prefs.selected : prefs.startup;
  selected =
    env.providers[id] === true || prefs.profiles.some((r) => r.id === id)
      ? id
      : null;
}
function syncPreferences() {
  // Keep the session-only model choice when refreshing the project list.
  loadPreferences({ ...env.settings, selected });
}
function policyDetail(item) {
  if (!item.permissions.draw)
    return tr(
      "保留方案和设计预览，绘制新工程已关闭。",
      "Planning and preview only. Drawing is off.",
    );
  if (item.base === "super" && !item.permissions.auto)
    return tr(
      "自主规划和复核。绘制前由你确认。",
      "Plan and review autonomously. You confirm before drawing.",
    );
  if (item.base === "pro" && !item.permissions.step)
    return tr(
      "核对接口与电气约束。详细分析会消耗更多 Token。",
      "Review interfaces and electrical limits. Detailed analysis uses more tokens.",
    );
  return styleFor(item.base).detail;
}
function modeToggle() {
  const m = styleFor(workMode),
    name = policy().name || m.name,
    button = $("#workMode");
  button.innerHTML = ic(m.icon) + `<span>${esc(name)}</span>` + ic("chev");
  button.dataset.mode = modeId;
  button.setAttribute("aria-label", tr("工作模式：", "Work mode: ") + name);
  button.title = name + " · " + policyDetail(policy());
}
function hideModes(focus = false) {
  $("#modeList").hidden = true;
  $("#workMode").setAttribute("aria-expanded", "false");
  if (focus) $("#workMode").focus();
}
function showModes() {
  const menu = $("#modeList");
  if (!menu.hidden) return hideModes(true);
  menu.innerHTML = Object.entries(env.settings.options.modes)
    .map(([key, item]) => {
      const m = styleFor(item.base);
      return `<button type="button" role="menuitemradio" aria-checked="${modeId === key}" data-act="chooseMode" data-value="${key}">${ic(m.icon)}<span><b>${esc(item.name || m.name)}</b><small>${item.name ? tr("自定义 · ", "Custom · ") + m.name : m.brief}</small></span>${modeId === key ? ic("check") : ""}</button>`;
    })
    .join("");
  menu.hidden = false;
  $("#workMode").setAttribute("aria-expanded", "true");
  menu.querySelector("[aria-checked=true]").focus();
}
document.addEventListener("pointerdown", (e) => {
  if (!e.target.closest("#modeList,#workMode")) hideModes();
});
document.addEventListener("keydown", (e) => {
  if ($("#modeList").hidden) return;
  if (e.key === "Tab") return hideModes();
  if (e.key === "Escape") {
    e.preventDefault();
    e.stopImmediatePropagation();
    return hideModes(true);
  }
  if (!["ArrowUp", "ArrowDown", "Home", "End"].includes(e.key)) return;
  e.preventDefault();
  const all = $all("#modeList button"),
    i = all.indexOf(document.activeElement);
  all[
    e.key === "Home"
      ? 0
      : e.key === "End"
        ? all.length - 1
        : (i + (e.key === "ArrowUp" ? -1 : 1) + all.length) % all.length
  ].focus();
});
// The dialog owns one draft. Navigating between panes never saves or discards fields.
let setup;
const tabNames = () => ({
  models: ["chip", tr("模型接入", "Models")],
  modes: ["scope", tr("工作模式", "Work modes")],
  controllers: ["board", tr("器件优选", "Preferred parts")],
  tools: ["cable", tr("本机工具", "Local tools")],
  experimental: ["experiment", tr("实验性功能", "Experimental features")],
  general: ["settings", tr("常规设置", "General")],
});
const chosenModel = () => $("#models")?.value || null;
const checked = (flag) => (flag ? "checked" : "");
const option = (id, name, active) =>
  `<option value="${esc(id)}" ${id === active ? "selected" : ""}>${esc(name)}</option>`;
const prefButton = (key, text, cls = "link") =>
  `<button type="button" class="${cls}" data-pref="${key}">${text}</button>`;
function settings(forDesign = false, page = "models", initialMode = modeId) {
  hideModes();
  const prefs = env.settings;
  setup = {
    ...structuredClone(prefs.options),
    mode: initialMode,
    adoptions: new Map(),
    detected: { ...prefs.detected },
  };
  const tabs = Object.entries(tabNames());
  dialog(
    `${ic("settings")} ${tr("工作台设置", "Settings")}`,
    `
    <div class="preferences">
      <nav class="pref-nav" aria-label="${tr("设置分类", "Settings pages")}">
      ${tabs.map(([id, [icon, label]]) => `<button type="button" data-page="${id}" aria-controls="pane-${id}">${ic(icon)}<span>${label}</span></button>`).join("")}
      <img class="pref-brand" src="/wordmark-light.svg" alt="" /></nav>
      ${tabs.map(([id, [, label]]) => `<section class="pref-page" id="pane-${id}" aria-label="${label}" hidden></section>`).join("")}
    </div>
    <div class="pref-foot"><div><div id="prefFeedback" role="status"></div><small id="prefNote">${forDesign ? tr("尚未发送。选好模型后，再次发送即可。", "Not sent. Choose a model, then send again.") : tr("设置仅保存在这台电脑上。", "Settings are saved on this computer.")}</small></div><span class="spacer"></span>${btn("close", tr("取消", "Cancel"))}${btn("apply", tr("应用设置", "Apply"), "primary")}</div>`,
    "settings-dialog",
  );
  modelPane();
  modePane();
  toolsPane();
  partPreferencesPane();
  generalPane();
  const body = $(".preferences");
  body.addEventListener("input", () => prefFeedback(""));
  body.onclick = (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.page) {
      if (b.dataset.page !== "tools") $("#healthResult").textContent = "";
      return switchPage(b.dataset.page);
    }
    if (b.id === "diagnose") return diagnose();
    if (b.dataset.tool) return selectTool(b.dataset.tool, b.dataset.method);
    if (b.dataset.pref) changePolicy(b.dataset.pref);
  };
  switchPage(page);
  if (prefs.warning) prefFeedback(prefs.warning, true);
  // A close event may still be queued from the guide that opened Settings.
  const cleanup = () => {
    if (modal.open && body.isConnected) return;
    modal.removeEventListener("close", cleanup);
    const secret = body.querySelector("#apiKey");
    if (secret) secret.value = "";
    if (body.isConnected) setup = null;
  };
  modal.addEventListener("close", cleanup);
}
function permissionSettings(key) {
  settings(false, "modes");
  const control = $(`[data-allow=${key}]`);
  control.focus();
  prefFeedback(
    tr(
      `请先开启「${control.getAttribute("aria-label")}」，再回到原方案继续。`,
      `Enable ${control.getAttribute("aria-label")} to continue.`,
    ),
  );
}
function switchPage(page) {
  if (page === "experimental") experimentalPane();
  for (const b of $all(".pref-nav button")) {
    const active = b.dataset.page === page;
    b.setAttribute("aria-current", active ? "page" : "false");
    $("#pane-" + b.dataset.page).hidden = !active;
  }
  prefFeedback("");
}
function prefFeedback(text, failed = false) {
  const line = $("#prefFeedback");
  if (!line) return;
  line.textContent = text;
  line.classList.toggle("failed", failed);
  $("#prefNote").hidden = !!text;
}
function thinkingLabel(mode) {
  return {
    auto: tr("自动", "Auto"),
    on: tr("开启思考", "Thinking on"),
    off: tr("关闭思考", "Thinking off"),
  }[mode];
}
function modelPane() {
  const choices = [
    ...env.settings.profiles,
    ...Object.keys(env.providers)
      .filter((id) => env.providers[id])
      .map((id) => ({ id, label: names[id] })),
  ];
  const add = (cls) =>
    btn("editModel", ic("plus") + tr("添加模型", "Add model"), cls);
  $("#pane-models").innerHTML =
    `<div id="modelList"><div class="pref-head"><h3>${tr("模型接入", "Models")}</h3>${choices.length ? add("outline") : ""}</div>
    ${
      choices.length
        ? `<label class="field" for="models">${tr("当前模型", "Current model")}</label>
      <select id="models">${option("", tr("点击选择模型", "Choose a model"), selected || "")}${choices.map((item) => option(item.id, item.label, selected)).join("")}</select>
      <div id="connectionInfo"></div>
      <div class="probe-row">${btn("probe", ic("cable") + tr("测试连接", "Test connection"), "outline")}<small>${tr("用固定需求验证方案结构，1 次请求，可能计费。", "One fixed outline test. Charges may apply.")}</small></div>`
        : `<div class="model-empty"><b>${tr("添加第一个模型", "Connect your first model")}</b><p>${tr("准备好服务商提供的接口地址、模型 ID 和 API Key，即可开始设计。也可以接入正在本机运行的模型。", "Enter the endpoint, model ID and API key from your provider, or connect a local model server.")}</p>${add("primary")}</div>`
    }
    </div><div id="modelEditor" hidden></div>
    <label class="remember"><input type="checkbox" id="remember" ${checked(env.settings.startup)}>${tr("下次启动沿用所选模型", "Remember this model on startup")}</label>
    <div class="pref-help"><details><summary>${tr("模型、费用与数据", "Models, billing and data")}</summary>${tr("支持 OpenAI 兼容的 Chat Completions 和 Responses。切换不发送内容。设计时按需发送需求、追问、规格、候选接线和板尺寸，不上传整个工程。远程预览最多 4 次请求，超能模式最多 5 次。本机预览含自动纠正最多 7 次，查找器件另计。测试连接只发送固定的小夜灯需求及方案格式，不发送当前输入或工程。", "Supports Chat Completions and Responses. Switching sends nothing. A design request may include specifications, questions, wiring and dimensions, not the entire project. Up to 4 remote calls per preview, 5 in Super, or 7 locally including corrections, plus parts searches. Tests send only a fixed night-light task and outline instructions, not your input or project.")}</details>
    <details><summary>${tr("使用已有环境变量", "Environment variables")}</summary>${tr("要使用 DeepSeek，可设置 ALECE_DEEPSEEK_API_KEY 后重启工作台。其他服务请用「添加模型」。", "For DeepSeek, set ALECE_DEEPSEEK_API_KEY and restart the workbench. For other services, choose Add model.")}</details></div>`;
  const update = () => {
    const item = choices.find((x) => x.id === chosenModel());
    $("#remember").disabled = !item;
    if (!$("#models")) return;
    $("#modelList [data-act=probe]").disabled = !item;
    const detail = $("#connectionInfo");
    if (!item) {
      detail.innerHTML = `<small>${tr("从已配置的连接中选择。应用设置后，新请求将使用该模型。", "Choose a saved connection. New requests will use it after you apply.")}</small>`;
    } else if (!item.base_url) {
      detail.innerHTML = `<span class="tool-state ready">${tr("环境变量已配置", "From environment")}</span><small>${tr("在系统环境变量中管理此连接。", "Manage this connection in your environment variables.")}</small>`;
    } else {
      const format = {
        chat: "Chat Completions",
        responses: "Responses",
        llama: `${tr("本地模型 · 结构化输出", "Local model · Structured output")} · ${thinkingLabel(item.thinking || "off")}`,
      }[item.protocol];
      detail.innerHTML = `<div><b>${esc(item.model)}</b><small>${format} · ${esc(item.base_url)}</small></div>${btn("editModel", ic("pen") + tr("编辑连接", "Edit"), "link", item.id)}`;
    }
  };
  if ($("#models"))
    $("#models").onchange = () => {
      update();
      if (chosenModel() !== selected) {
        prefFeedback(
          tr(
            "应用后保留输入和对话，待确认的图纸需重新预览。",
            "Your conversation and input stay. Pending drawings need a new preview.",
          ),
        );
      }
    };
  update();
}
function editModel(id) {
  const row = env.settings.profiles.find((x) => x.id === id),
    editor = $("#modelEditor");
  editor.dataset.id = id || "";
  editor.hidden = false;
  $("#modelList").hidden = true;
  $("#remember").disabled = false;
  editor.innerHTML = `<div class="pref-head"><h3>${row ? tr("编辑模型", "Edit model") : tr("添加模型", "Add model")}</h3>${btn("backModels", tr("返回列表", "Back to models"), "link")}</div>
  <div class="pref-grid"><label>${tr("接口格式", "API format")}<select id="apiFormat"><option value="chat">Chat Completions</option><option value="responses">Responses</option><option value="llama">${tr("本地模型 · 结构化输出", "Local model · Structured output")}</option></select></label>
  <label>${tr("连接名称", "Name")} <small>${tr("选填", "Optional")}</small><input id="apiLabel" autocomplete="off" maxlength="100" placeholder="${tr("例如：实验室模型", "e.g. Lab model")}"/></label></div>
  <div id="llamaHelp" hidden>
    <label>${tr("思考模式", "Reasoning")}<select id="apiThinking">${["auto", "off", "on"].map((value) => option(value, thinkingLabel(value), row?.thinking || "auto")).join("")}</select></label>
    <small>${tr("适用于支持 JSON Schema 和思考开关的本机服务，如 Strata、llama.cpp。自动模式仅在电路复核时请求思考，生成方案时关闭。开启思考需要服务支持思考预算，耗时可能更长。", "For local servers supporting JSON Schema and thinking controls, such as Strata or llama.cpp. Auto requests thinking only for circuit review, not planning. Thinking requires budget support and may take longer.")}</small>
  </div>
  <small id="chatHelp" hidden>${tr("使用本机 Strata 或 llama.cpp？如支持 JSON Schema，建议选择「本地模型 · 结构化输出」以控制思考额度。", "Using local Strata or llama.cpp? Choose Local model · Structured output if your server supports JSON Schema and thinking controls.")}</small>
  <label>Base URL<input type="url" id="apiBase" spellcheck="false" autocomplete="off" maxlength="320"/></label>
  <label>${tr("模型 ID", "Model ID")}<input id="apiModel" spellcheck="false" autocomplete="off" placeholder="${tr("服务商提供的模型名", "Model name from your provider")}" maxlength="160"/></label>
  <label>API Key<input type="password" id="apiKey" autocomplete="new-password" spellcheck="false" maxlength="1024" placeholder="${row ? tr("留空保留原密钥，换地址或协议请重填", "Leave blank to keep the key for the same URL and protocol") : tr("本机回环服务可留空", "Optional for localhost")}"/></label>
  <small>${tr("密钥由 Windows 当前用户加密保存，不写入工程。远程仅支持 HTTPS。", "Windows encrypts this key for your account. It stays out of the project. HTTPS required for remote servers.")}</small>
  <div class="probe-row">${btn("probe", tr("测试连接", "Test connection"), "outline")}<small>${tr("用固定需求验证方案结构，1 次请求，可能计费。", "One fixed outline test. Charges may apply.")}</small>${row ? btn("removeModel", tr("删除连接", "Delete"), "danger") : ""}</div>`;
  if (row) {
    $("#apiFormat").value = row.protocol;
    $("#apiBase").value = row.base_url;
    $("#apiLabel").value = row.label;
    $("#apiModel").value = row.model;
  }
  const format = $("#apiFormat");
  format.onchange = () => {
    $("#llamaHelp").hidden = format.value !== "llama";
    $("#chatHelp").hidden = format.value !== "chat" || !isLoopback($("#apiBase").value);
    $("#apiBase").placeholder =
      format.value === "llama"
        ? "http://127.0.0.1:8080/v1"
        : "https://api.example.com/v1";
  };
  $("#apiBase").oninput = format.onchange;
  format.onchange();
  $("[data-act=apply]").textContent = tr("保存并选用", "Save and use");
  prefFeedback("");
  $("#apiLabel").focus();
}
function modePane() {
  const pane = $("#pane-modes"),
    current = setup.modes[setup.mode],
    base = current.base;
  const custom = setup.mode.startsWith("custom-");
  const info = env.settings.instructions[base];
  const flags = current.permissions;
  const keys = Object.keys(styles);
  const choices = Object.entries(setup.modes)
    .map(([key, item]) => {
      const m = styleFor(item.base);
      return `<label class="work-choice"><input type="radio" name="work-mode" value="${key}" ${checked(key === setup.mode)}>${ic(m.icon)}<span>${esc(item.name || m.name)}</span></label>`;
    })
    .join("");
  const permissions = [
    [
      "parts",
      tr("查询器件库", "Parts lookup"),
      tr(
        "按需求在嘉立创 EDA 中查找和核对零件。",
        "Look up components in the LCEDA library.",
      ),
    ],
    [
      "draw",
      tr("绘制新工程", "Draw projects"),
      tr(
        "确认后新建工程副本，原版保持不变。",
        "Create a new copy after confirmation. Keep the original unchanged.",
      ),
    ],
    [
      "step",
      tr("允许使用 FreeCAD", "Allow FreeCAD"),
      tr(
        "用于手动导出板框和匹配自购件。自动装配检查另在「实验性功能」中开启。",
        "Allows board export and manual part matching. Enable automatic fit checks separately in Experimental features.",
      ),
      base === "teach" && tr("教学模式不可用。", "Unavailable in Teaching mode."),
    ],
    [
      "auto",
      tr("允许自动绘制", "Automatic drawing"),
      tr(
        "发送前仍需勾选本次授权，通过检查后开始绘制。",
        "Requires a one-time opt-in before sending. Draws after checks.",
      ),
      base !== "super"
        ? tr("仅超能模式可用。", "Super only.")
        : (!flags.draw || !flags.parts) &&
          tr("请先开启查库和绘制。", "Enable lookup and drawing first."),
    ],
  ];
  pane.innerHTML = `<div class="pref-head"><h3>${tr("工作模式", "Work modes")}</h3>${prefButton("new", ic("plus") + tr("自定义模式", "Custom mode"), "outline")}</div>
    <div class="work-choices" role="radiogroup" aria-label="${tr("当前模式", "Active mode")}">${choices}</div>
    ${
      custom
        ? `<div class="pref-grid"><label>${tr("模式名称", "Mode name")}<input id="modeName" maxlength="20" value="${esc(current.name)}"></label>
      <label>${tr("基础模式", "Based on")}<select id="modeBase">${keys.map((key) => option(key, styleFor(key).name, base)).join("")}</select></label></div>`
        : ""
    }
    <p class="mode-intro">${policyDetail(current)}</p>
    ${["pro", "super"].includes(base) ? `<p class="mode-intro">${tr(
      "复杂按键线束可单独提取脚序。多键、音频或多总线整机可在查库后分配主控引脚。两项都使用当前模型，额度不足时优先接线和独立复核。",
      "A specialist can extract complex switch pinouts or allocate controller pins for multiple controls, audio or buses after lookup. Both use the current model. Wiring and independent review take priority.",
    )}</p>` : ""}
    <div class="pref-subhead"><b>${tr("模式提示词", "Mode instructions")}</b>${prefButton("reset", tr("重置此模式", "Reset mode"))}</div>
    <div class="instructions" lang="zh-CN">${esc(info.planner)}${info.compiler ? `<details><summary>${tr("接线提示词", "Wiring instructions")}</summary>${esc(info.compiler)}</details>` : ""}</div>
    <label class="prompt-label">${tr("补充提示词", "Additional instructions")} <small>${tr("随设计请求发送，不改变工程校验规则。", "Sent with design requests. Engineering checks still apply.")}</small>
    <textarea id="modePrompt" rows="2" maxlength="400" placeholder="${tr("例如：优先选择容易手工焊接的元件，并解释原因。", "Prefer hand-solderable parts and explain why.")}">${esc(current.prompt)}</textarea></label>
    <div class="pref-subhead"><b>${tr("操作权限", "Permissions")}</b><small>${tr("仅对当前模式生效", "For this mode only")}</small></div>
    <div class="permissions">${permissions.map(([key, title, note, reason]) => `<label class="permission"><span><b>${title}</b><small>${note}${reason ? ` ${reason}` : ""}</small></span><input type="checkbox" role="switch" data-allow="${key}" aria-label="${title}" ${checked(flags[key])} ${reason ? "disabled" : ""}></label>`).join("")}</div>
    ${custom ? prefButton("remove", tr("删除此模式", "Delete this mode"), "danger") : ""}`;
  $("[data-pref=new]").disabled = Object.keys(setup.modes).length >= 12;
  pane.onchange = ({ target: el }) => {
    if (el.name === "work-mode") {
      setup.mode = el.value;
      modePane();
      $(".work-choice input:checked").focus({ preventScroll: true });
    } else if (el.id === "modeBase") {
      current.base = el.value;
      // Changing the base cannot silently elevate previously disabled capabilities.
      if (current.base === "teach") flags.step = false;
      if (!flags.step) current.outputs.case_check = false;
      if (current.base !== "super") flags.auto = false;
      modePane();
      $("#modeBase").focus({ preventScroll: true });
    } else if (el.dataset.allow) {
      flags[el.dataset.allow] = el.checked;
      if (!flags.step) current.outputs.case_check = false;
      if (!flags.draw || !flags.parts) flags.auto = false;
      modePane();
      $(`[data-allow=${el.dataset.allow}]`).focus({ preventScroll: true });
    }
  };
  $("#modePrompt").oninput = (e) => (current.prompt = e.target.value);
  if (custom)
    $("#modeName").oninput = (e) => {
      current.name = e.target.value;
      $(".work-choice:has(:checked) span").textContent =
        current.name || tr("未命名", "Untitled");
    };
}
function changePolicy(action) {
  const item = setup.modes[setup.mode];
  if (action === "new") {
    if (Object.keys(setup.modes).length >= 12) return;
    setup.mode =
      "custom-" + crypto.randomUUID().replaceAll("-", "").slice(0, 12);
    let number = 1,
      name;
    do {
      name = tr("我的模式 ", "My mode ") + number++;
    } while (Object.values(setup.modes).some((m) => m.name === name));
    setup.modes[setup.mode] = { ...structuredClone(item), name };
  } else if (action === "remove" && setup.mode.startsWith("custom-")) {
    delete setup.modes[setup.mode];
    setup.mode = item.base;
  } else if (action === "reset") {
    item.prompt = "";
    item.outputs = { ...env.settings.output_defaults[item.base] };
    item.permissions = {
      parts: true,
      draw: true,
      step: item.base !== "teach",
      auto: item.base === "super",
    };
  }
  modePane();
  if (action === "new") {
    $("#modeName").focus();
    $("#modeName").select();
  }
  prefFeedback(
    tr("点击「应用设置」保存更改。", "Click Apply to save your changes."),
  );
}
function outputSummary(flags) {
  const items = [tr("原理图和 PCB", "Schematics and PCB")];
  if (flags.case) items.push(tr("外壳设计", "Enclosure design"));
  if (flags.case_check) items.push(tr("装配检查", "Fit check"));
  if (flags.firmware) items.push(tr("固件源码", "Firmware source"));
  if (flags.compile) items.push(tr("编译", "Build"));
  return items.join(" · ");
}
function experimentalPane() {
  const pane = $("#pane-experimental");
  const item = setup.modes[setup.mode], flags = item.outputs;
  const toggle = (key, title, note, parent) =>
    `<label class="permission${parent ? " dependent" : ""}">
      <span><b>${title}</b><small id="help-${key}">${note}</small></span>
      <input type="checkbox" role="switch" data-output="${key}" aria-label="${title}"
        aria-describedby="help-${key}" ${checked(flags[key])}
        ${(parent && !flags[parent]) || (key === "case_check" && !item.permissions.step) ? "disabled" : ""}>
    </label>`;
  const checkHint = !item.permissions.step
    ? item.base === "teach"
      ? tr("教学模式不运行 FreeCAD。", "FreeCAD is unavailable in Teaching mode.")
      : tr("请先在「工作模式」中允许使用 FreeCAD。", "Allow FreeCAD in Work modes first.")
    : !flags.case
      ? tr("开启「生成外壳」后可选。", "Enable enclosure generation first.")
      : !setup.detected.freecad
        ? tr("未找到 FreeCAD。可在「本机工具」中配置，缺少时仅保存设计源文件。", "Set up FreeCAD in Local tools. Without it, only source files are saved.")
        : tr("在本机检查外壳、按键和电路板是否相互挤占。仍需实物试装。", "Check the enclosure, buttons and PCB for overlap locally. A physical fit test is still needed.");
  pane.innerHTML = `<div class="pref-head"><h3>${tr("实验性功能", "Experimental features")}</h3>
    <button class="link" type="button" id="resetOutputs">${tr("恢复默认", "Reset defaults")}</button></div>
    <label class="general-field output-mode"><span><b>${tr("当前工作模式", "Active work mode")}</b>
      <small>${tr("按模式保存，仅影响新生成的工程。", "Saved per mode for new projects only.")}</small></span>
      <select id="outputMode">${Object.entries(setup.modes).map(([key, m]) => option(key, m.name || styleFor(m.base).name, setup.mode)).join("")}</select></label>
    <div class="output-summary">${ic("board")}<span>${esc(outputSummary(flags))}</span></div>
    <div class="output-group">
      ${toggle("case", tr("生成外壳", "Generate enclosure"), tr("按实际板框和器件位置生成外壳源文件。缺少器件模型时可能下载原厂公开模型。", "Create enclosure sources from the PCB and part positions. Missing models may be downloaded from the manufacturer."))}
      ${toggle("case_check", tr("FreeCAD 装配检查", "FreeCAD fit check"), checkHint, "case")}
    </div>
    <div class="output-group">
      ${toggle("firmware", tr("生成固件", "Generate firmware"), tr("支持部分按键、定时、指示灯和短音播放。无法核实动作时只生成输入诊断源码。", "Supports some buttons, timers, indicators and short sounds. Unverified actions are left out of input diagnostics."))}
      ${toggle("compile", tr("编译固件", "Compile firmware"), flags.firmware
        ? setup.detected.platformio
          ? tr("通过本机 PlatformIO 构建，首次可能下载工具链。不会烧录设备。", "Build with local PlatformIO. The first build may download tools. No device is flashed.")
          : tr("未找到 PlatformIO。可在「本机工具」中选择，缺少时只保存源码。", "Select PlatformIO in Local tools. Without it, only source files are saved.")
        : tr("开启「生成固件」后可选。", "Enable firmware generation first."), "firmware")}
    </div>
    <small class="output-note">${item.permissions.draw
      ? tr("仅对支持的整机设计生效。PCB 的电气和布线检查始终保留。", "Available for supported system designs. PCB electrical and routing checks stay on.")
      : tr("当前模式已关闭绘制工程。请先在「工作模式」中开启。", "Project drawing is disabled in Work modes.")}</small>`;
  pane.onchange = ({ target }) => {
    const key = target.dataset.output;
    if (target.id === "outputMode") {
      setup.mode = target.value;
      modePane();
    } else if (key) {
      flags[key] = target.checked;
      if (!flags.case) flags.case_check = false;
      if (!flags.firmware) flags.compile = false;
    } else return;
    experimentalPane();
    $(key ? `[data-output=${key}]` : "#outputMode").focus({ preventScroll: true });
  };
  $("#resetOutputs").onclick = () => {
    item.outputs = { ...env.settings.output_defaults[item.base] };
    if (!item.permissions.step) item.outputs.case_check = false;
    experimentalPane();
    $("#resetOutputs").focus();
    prefFeedback(tr("已恢复本模式的生成选项。应用设置后生效。", "Output defaults restored for this mode. Apply to save."));
  };
}
function toolsPane() {
  const toolList = [
    [
      "eda",
      "board",
      tr("嘉立创 EDA 专业版", "LCEDA Pro"),
      tr(
        "查询器件、绘制并重新打开工程。选择 lceda-pro.exe。",
        "Look up parts, draw and reopen projects. Choose lceda-pro.exe.",
      ),
      "https://lceda.cn/page/download",
    ],
    [
      "freecad",
      "cube",
      "FreeCAD",
      tr(
        "基本装配检查与 STEP、STL 导出。选择 FreeCAD.exe 或它自带的 python.exe。",
        "Basic assembly checks and STEP/STL export. Choose FreeCAD.exe or its bundled python.exe.",
      ),
      tr(
        "https://www.freecad.org/zh/download/",
        "https://www.freecad.org/download/",
      ),
    ],
  ];
  toolList.push([
    "platformio", "chip", "PlatformIO",
    tr("仅编译固件时使用。选择安装目录下的 Scripts/pio.exe。", "Only used to compile firmware. Choose Scripts/pio.exe in the installed environment."),
    "https://platformio.org/install/cli",
  ]);
  $("#pane-tools").innerHTML =
    `<div class="pref-head"><h3>${tr("本机工具", "Local tools")}</h3><button type="button" id="diagnose" class="outline">${ic("refresh")}${tr("环境诊断", "Run diagnostics")}</button></div>
    <div class="health-box"><small>${tr("检查已应用的工具路径和当前所选模型，调用 EDA 的 --help。不请求模型，不打开工程。", "Checks applied tool paths and the selected model. Runs EDA --help without contacting models or opening projects.")}</small><div id="healthResult" role="status"></div></div>
    ${toolList
      .map(([kind, icon, name, usage, link]) => {
        const action = (method, label, cls = "link") =>
          `<button class="${cls}" type="button" data-tool="${kind}" data-method="${method}">${label}</button>`;
        return `<div class="tool-entry"><div class="pref-subhead"><b>${ic(icon)} ${name}</b><span class="tool-state" id="state-${kind}"></span></div>
        <p>${usage}</p><div class="tool-input"><input type="text" id="path-${kind}" aria-label="${name} ${tr("路径", "path")}" autocomplete="off" spellcheck="false" maxlength="1024" placeholder="${tr("粘贴路径，或点击右侧浏览", "Paste a path or browse")}">${action("browse", ic("folder") + tr("浏览…", "Browse…"), "outline")}</div>
        <div class="tool-actions">${action("search", ic("refresh") + tr("重新搜索", "Search again"))}${action("check", tr("检查路径", "Check path"))}${action("reset", tr("恢复自动查找", "Use automatic path"))}<a target="_blank" rel="noreferrer noopener" href="${link}">${tr("官方下载", "Download")} ↗</a></div></div>`;
      })
      .join("")}
    <small>${tr("自动查找会检查环境变量、系统路径和常用安装目录。找到程序后，在首次使用时核对运行结果。", "Checks environment variables, PATH and common install folders. Runtime results are verified when the tool is used.")}</small>`;
  for (const [kind] of toolList) {
    updateTool(kind);
    const field = $("#path-" + kind);
    field.oninput = () => {
      setup.tools[kind] = field.value.trim();
      setup.detected[kind] = null;
      updateTool(kind, true);
    };
  }
}
function diagnose() {
  return prefRequest(async () => {
    const output = $("#healthResult");
    output.textContent = "";
    if (Object.keys(setup.tools).some((k) => setup.tools[k] !== env.settings.options.tools[k]))
      return prefFeedback(tr("工具路径尚未保存。请先应用设置，再运行诊断。", "Apply changes to tool paths before running diagnostics."), true);
    prefFeedback(tr("正在检查本机环境…", "Checking this computer…"));
    const result = await call("health", {
      provider: chosenModel(),
      english: document.documentElement.lang === "en",
    });
    output.innerHTML = result.checks.map((row) =>
      `<div class="health-line"><b>${esc(row.label)}</b><span class="tool-state ${row.state === "ok" ? "ready" : ""}">${esc(row.state === "ok" ? tr("正常", "OK") : row.state === "optional" ? tr("可选", "Optional") : tr("待处理", "Check"))}</span><span>${esc(row.message)}</span></div>`
    ).join("");
    prefFeedback(result.ok ? tr("基础环境检查通过。", "Basic checks passed.") : tr("有待处理项，仍可离线核对已有 PCB。", "Some checks need attention. You can still check a PCB offline."), !result.ok);
  });
}
function updateTool(kind, editing = false) {
  $("#healthResult").textContent = "";
  const status = $("#state-" + kind),
    path = setup.detected[kind],
    manual = setup.tools[kind];
  if (!editing) $("#path-" + kind).value = manual || path || "";
  status.classList.toggle("ready", !!path);
  status.textContent = path
    ? manual
      ? tr("已找到 · 手动指定", "Found · Manual")
      : tr("已找到 · 自动", "Found · Automatic")
    : editing
      ? tr("待检查", "Unchecked")
      : tr("未找到", "Not found");
  $(`[data-tool=${kind}][data-method=reset]`).hidden = !manual;
}
function selectTool(kind, method) {
  return prefRequest(async () => {
    const path = $("#path-" + kind).value.trim();
    const action = method === "reset" ? "search" : method;
    prefFeedback(
      action === "browse"
        ? tr(
            "请在系统窗口中选择程序…",
            "Choose the executable in the system dialog…",
          )
        : tr("正在检查安装位置…", "Checking the installation…"),
    );
    const result = await call("tool_path", { kind, action, path });
    if (result.cancelled) return prefFeedback("");
    if (method === "search" && setup.tools[kind]) {
      if (!result.path)
        return prefFeedback(
          tr(
            "没有自动找到其他安装，已保留手动路径。",
            "No automatic match. Manual path retained.",
          ),
        );
      if (result.path !== path)
        return prefFeedback(
          tr("自动找到：", "Found: ") +
            result.path +
            tr(
              "。选择「恢复自动查找」可改用该路径。",
              ". Use automatic path to switch.",
            ),
        );
    }
    setup.detected[kind] = result.path;
    if (method === "browse" || (method === "check" && setup.tools[kind]))
      setup.tools[kind] = result.path;
    if (method === "reset") setup.tools[kind] = "";
    updateTool(kind);
    prefFeedback(
      result.path
        ? tr(
            "已找到匹配的程序。应用设置后生效。",
            "Program found. Apply to use this path.",
          )
        : tr(
            "未找到程序。可以浏览选择或从官网下载。",
            "Not found. Browse or download the application.",
          ),
    );
  });
}
function selectionPanel(category, groups, render, limit) {
  const query = $("#partNeed"), result = $("#partFindings");
  const clear = () => { result.replaceChildren(); result.onclick = null; };
  const changed = (a, b) => JSON.stringify(a) !== JSON.stringify(b);
  const link = (href, label) => href
    ? `<a class="part-source" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>` : "";
  const search = (expand, refresh = false) => prefRequest(async () => {
    clear();
    const original = env.settings.options;
    if (setup.mode !== modeId || changed(setup.modes[modeId], policy()) ||
        setup.general.design_preference !== original.general.design_preference ||
        changed(setup.tools, original.tools) || changed(setup.controllers, original.controllers) ||
        changed(setup.components, original.components) || profileForm()) {
      return prefFeedback(tr("先应用已修改的设置，再按当前偏好选型。", "Apply pending settings before selecting parts."), true);
    }
    if (!query.value.trim()) return prefFeedback(tr("请填写用途和条件。", "Enter the use case and constraints."), true);
    prefFeedback(tr("正在核对需求、器件库和选型依据…", "Checking your criteria, catalog and sources…"));
    const { items, reused, calls } = await call("select_parts", {
      category: category.value, text: query.value.trim(), expand, refresh,
      provider: chosenModel(), work_mode: modeId,
    });
    if (!items.length) return prefFeedback(tr(`模型请求 ${calls.length} 次，没有符合条件的候选项。`, `${calls.length} model calls. No candidates for these criteria.`));
    const rows = groups[category.value];
    result.innerHTML = items.map((item, i) => {
      const info = item.evidence;
      const seen = rows.find(r => r.model === item.model);
      const facts = [item.observed?.code || info?.code, item.observed?.maker || info?.maker,
        item.observed?.package || info?.package, item.pins && `${item.pins} ${tr("脚", "pins")} · ${item.pads} ${tr("焊盘", "pads")}`].filter(Boolean);
      return `<article><div class="part-heading"><b>${esc(item.model)}</b>
        ${item.selection_ticket ? `<button type="button" class="outline" data-adopt="${i}">${seen ? tr("记住本次选型", "Remember selection") : tr("加入优选", "Add to preferred parts")}</button>` : ""}
        ${reused ? `<button type="button" class="outline" data-refresh>${tr("重新选型并查库", "Select and look up again")}</button>` : ""}</div>
        ${reused ? `<small>${tr("已复用，上次查库", "Reused, last checked")} ${esc(item.checked)}</small>` : ""}
        <small>${esc(facts.join(" · "))}</small>
        ${item.gaps.length ? `<small class="part-gap">${tr("暂缓入库", "On hold")} · ${esc(item.gaps.join(" / "))}</small>` : ""}
        ${info?.role ? `<small>${esc(info.role)}</small>` : ""}
        ${item.reason ? `<small><b>${tr("选型依据", "Selection")}</b> · ${esc(item.reason)}</small>` : ""}
        ${item.review ? `<small><b>${tr("独立复核", "Review")}</b> · ${esc(item.review)}</small>` : ""}
        ${info?.limits ? `<details><summary>${tr("原厂资料与限制", "Manufacturer limits")}</summary><small>${esc(info.limits)}</small></details>` : ""}
        ${info?.sampled ? `<small>${esc(info.sampled)} ${tr("现货快照", "stock snapshot")} ${info.stock} · ${tr("对比", "Compare")} ${esc(info.alternative)}</small>` : ""}
        ${info ? `<small>${link(info.shop, tr("商城", "LCSC"))} ${link(info.source, info.datasheet)} ${link(info.example, info.case)}</small>` : ""}
        </article>`;
    }).join("");
    result.onclick = (event) => {
      if (event.target.closest("[data-refresh]")) return search(false, true);
      const button = event.target.closest("[data-adopt]");
      if (!button) return;
      const item = items[Number(button.dataset.adopt)];
      const model = item.model;
      const row = rows.find(r => r.model === model);
      if (!row && rows.length >= limit) return prefFeedback(tr("本类已满。", "Category full."), true);
      if (!row) rows.push({ model, enabled: true, ...(!item.evidence.builtin && { code: item.evidence.code }) });
      else if (!item.evidence.builtin) row.code = item.evidence.code;
      setup.adoptions.set(model, item);
      render();
      clear();
      prefFeedback(tr(`已选择 ${model}，应用设置后可复用。`, `${model} selected. Apply settings to reuse it.`));
    };
    prefFeedback(reused
      ? tr("本次未请求模型或查库。设计时仍会重新核对。", "No model or catalog calls. Designs still recheck the part.")
      : tr(`模型请求 ${calls.length} 次。请核对资料后选择，应用设置才会保存。`, `${calls.length} model calls. Check the evidence and apply to save.`));
  });
  if (!policy().permissions.parts) {
    $("#partSelect").disabled = $("#partExpand").disabled = query.disabled = true;
    query.placeholder = tr("当前模式未开启查库权限。", "This mode does not allow catalog lookups.");
  }
  query.oninput = clear;
  $("#partSelect").onclick = () => search(false);
  $("#partExpand").onclick = () => search(true);
  return clear;
}
function partPreferencesPane() {
  const pane = $("#pane-controllers");
  const { controller_defaults, controller_limit: limit, component_catalog } = env.settings;
  const categories = {
    controllers: { label: ["主控", "MCUs"], models: controller_defaults },
    ...component_catalog,
  };
  const groups = { controllers: setup.controllers, ...setup.components };
  const catalog = Object.assign({}, ...Object.values(categories).map(g => g.models));
  pane.innerHTML = `
    <div class="pref-head"><h3>${tr("器件优选", "Preferred parts")}</h3>
      <button type="button" class="link" id="mcuReset">${tr("恢复本类默认", "Reset category")}</button></div>
    <p class="mode-intro">${tr("按需求优先考虑已启用的器件。停用可阻止自动选用，移除只取消偏好。手动查库不受影响。", "Enabled parts are preferred when relevant. Disable to block automatic selection or remove to clear a preference. Manual lookup stays available.")}</p>
    <form id="mcuAdd">
      <select id="partCategory" aria-label="${tr("器件分类", "Part category")}">
        ${Object.entries(categories).map(([key, group]) => option(key, tr(...group.label), "controllers")).join("")}
      </select>
      <input type="text" id="mcuName" maxlength="48" autocomplete="off" spellcheck="false" aria-label="${tr("系列或型号", "Family or model")}">
      <input type="text" id="partCode" maxlength="13" autocomplete="off" spellcheck="false" aria-label="${tr("立创编号", "LCSC code")}" placeholder="${tr("C 号（可选）", "C no. (optional)")}">
      <button type="submit" class="outline">${ic("plus")}${tr("添加", "Add")}</button>
    </form>
    <details class="selection-panel">
      <summary>${tr("硬件选型代理", "Part selection agent")}</summary>
      <small>${tr("按上方分类独立选型。优先复用已确认的相同需求，扩库只找新型号。新选型会把条件和相关型号发给所选模型，最多调用两次，并用临时空工程只读查库。不会绘图。", "Use the category above. Reuse saved criteria or expand with new parts. A new search sends the criteria and relevant models to your chosen provider for up to two calls and checks a blank LCEDA project. No drawing.")}</small>
      <input type="text" id="partNeed" maxlength="240" autocomplete="off" aria-label="${tr("器件需求", "Part requirements")}" placeholder="${tr("用途、接口、电压、封装等条件", "Use case, interface, voltage and package")}">
      <div><button type="button" class="primary" id="partSelect">${tr("按需求选型", "Select part")}</button>
        <button type="button" class="outline" id="partExpand">${tr("扩展本类", "Expand category")}</button></div>
      <div id="partFindings" aria-live="polite"></div>
    </details>
    <div class="pref-subhead"><b id="partGroupName"></b><small id="mcuCount" aria-live="polite"></small></div>
    <div id="mcuList"></div>
    <small>${tr("内置型号按唯一 C 号查库，停用主控系列将同时停用其变体。自定义项须核实，未绑定时仅接受唯一精确匹配。库存另查。", "Built-ins use a single LCSC code. Disabling an MCU family blocks its variants. Custom entries require verification and a unique match. Check stock separately.")}</small>`;
  const input = $("#mcuName"), codeField = $("#partCode"), list = $("#mcuList"), reset = $("#mcuReset");
  const category = $("#partCategory");
  let rows, defaults;
  const count = () => {
    const on = rows.filter((r) => r.enabled).length;
    $("#mcuCount").textContent = `${on} / ${rows.length} ${tr("已启用", "enabled")}`;
  };
  const render = () => {
    count();
    list.innerHTML = rows.map(({ model, enabled, code }, i) => {
      const description = catalog[model];
      const saved = env.settings.selected_parts?.[model];
      const accepted = setup.adoptions.get(model)?.evidence ||
        (enabled && saved?.category === category.value && (saved.builtin || saved.code === code) && saved);
      const hint = accepted
        ? [accepted.code, accepted.maker, accepted.package, accepted.role, accepted.checked || tr("待应用", "Pending")].join(" · ")
        : description
        ? [description[2], description[4], description[5], tr(...description)].filter(Boolean).join(" · ")
        : [code, code ? tr("自定义 · 待查库", "Custom · unverified") : tr("自定义 · 未绑定 C 号", "Custom · unbound")].filter(Boolean).join(" · ");
      const href = accepted?.shop || (description?.[3] ? `https://item.szlcsc.com/${description[3]}.html` : `https://www.lcsc.com/product-detail/${description?.[2]}.html`);
      const source = accepted || description?.[2]
        ? `<a class="part-source" href="${href}" target="_blank" rel="noopener noreferrer" aria-label="${esc(model)} · ${tr("立创商城", "LCSC")}">${tr("商城", "LCSC")} ↗</a>`
        : "";
      return `<div class="mcu-row"><label class="permission">
        <input type="checkbox" data-mcu="${i}" aria-label="${tr("启用", "Enable")} ${esc(model)}" ${checked(enabled)}>
        <span><b>${esc(model)}</b><small>${esc(hint)}</small></span></label>
        ${source}<button type="button" class="link" data-remove-mcu="${i}" aria-label="${tr("移除", "Remove")} ${esc(model)}">${tr("移除", "Remove")}</button></div>`;
    }).join("") || `<p class="mode-intro">${tr("本类暂无优选，按需求自由选型。", "No preferences in this category.")}</p>`;
  };
  const clear = selectionPanel(category, groups, render, limit);
  list.onchange = ({ target }) => {
    clear();
    rows[target.dataset.mcu].enabled = target.checked;
    if (!target.checked) setup.adoptions.delete(rows[target.dataset.mcu].model);
    const index = target.dataset.mcu;
    render();
    $(`[data-mcu="${index}"]`)?.focus();
  };
  list.onclick = (e) => {
    const b = e.target.closest("[data-remove-mcu]");
    if (!b) return;
    const i = Number(b.dataset.removeMcu);
    clear();
    setup.adoptions.delete(rows[i].model);
    rows.splice(i, 1);
    render();
    ($(`[data-remove-mcu="${Math.min(i, rows.length - 1)}"]`) || input).focus();
    prefFeedback("");
  };
  $("#mcuAdd").onsubmit = (e) => {
    e.preventDefault();
    const raw = input.value.trim(), name = raw.toUpperCase();
    const key = env.settings.part_aliases?.[name] || name;
    const code = codeField.value.trim().toUpperCase();
    const fail = (message) => { input.select(); prefFeedback(message, true); };
    if ((category.value === "controllers" && (!/^[A-Za-z]/.test(raw) || raw.includes("/"))) || raw.includes("//") ||
        !/[A-Za-z]/.test(raw) || !/^[A-Za-z0-9][A-Za-z0-9._\/+-]{1,46}[A-Za-z0-9](?:,[0-9]{3})?$/.test(raw) || !/\d/.test(raw) || raw.includes("..") || /^C\d+$|^SK-/.test(key))
      return fail(tr("请填写有效的系列或型号，不要输入立创编号。", "Enter a family or model, not an LCSC code."));
    if (code && !/^C[1-9][0-9]{1,11}$/.test(code)) return fail(tr("请输入有效的立创编号。", "Enter a valid LCSC code."));
    if (code && ((catalog[key] && catalog[key][2] !== code) || Object.entries(catalog).some(([m,d]) => d[2] === code && key !== m) || Object.values(groups).flat().some(r => r.code === code && r.model !== key)))
      return fail(tr("该编号或型号已有其他绑定。", "Conflicting code or part number."));
    const existing = Object.keys(groups).find((id) => groups[id].some((r) => r.model.toUpperCase() === key));
    if (existing) {
      const label = tr(...categories[existing].label);
      return fail(tr(`该型号已在「${label}」中，可直接切换启用状态。`, `Already listed in ${label}. Use the switch to enable it.`));
    }
    if (rows.length >= limit) return fail(tr(`最多添加 ${limit} 项。`, `Limit: ${limit} entries.`));
    const model = Object.keys(defaults).find((m) => m.toUpperCase() === key) || key;
    clear();
    rows.push({ model, enabled: true, ...(code && !catalog[model] ? {code} : {}) });
    codeField.value = "";
    input.value = "";
    render();
    $(`[data-mcu="${rows.length - 1}"]`).focus();
    prefFeedback(tr(`已添加 ${model}，请应用设置。`, `${model} added. Apply to save.`));
  };
  reset.onclick = () => {
    const other = Object.entries(groups).filter(([id]) => id !== category.value).flatMap(([, entries]) => entries.map((r) => r.model.toUpperCase()));
    const names = Object.keys(defaults).filter((name) => !other.includes(name.toUpperCase()));
    clear();
    rows.forEach(r => setup.adoptions.delete(r.model));
    rows.splice(0, rows.length, ...names.map((model) => ({ model, enabled: true })));
    input.value = codeField.value = "";
    render();
    prefFeedback(tr("已恢复本类默认清单。应用设置后生效，取消可放弃更改。", "Defaults restored. Apply to save or cancel to discard."));
  };
  category.onchange = () => {
    clear();
    $("#partNeed").value = "";
    const group = categories[category.value];
    rows = groups[category.value];
    defaults = group.models;
    $("#partGroupName").textContent = tr(...group.label);
    input.value = codeField.value = "";
    input.placeholder = category.value === "controllers"
      ? tr("输入系列或型号，如 ESP32-C6", "Family or model, e.g. ESP32-C6")
      : tr("输入厂商型号", "Manufacturer part number");
    render();
  };
  category.onchange();
}
function generalPane() {
  const controls = [
    [
      "language",
      tr("工作台语言", "Workbench language"),
      tr(
        "用于设置和工作台导航。工程内容、提示词与部分工具信息保留原文。",
        "Settings and workbench navigation. Design content, prompts and some tool messages stay in their original language.",
      ),
      [
        ["zh-CN", "简体中文"],
        ["en", "English"],
      ],
    ],
    [
      "send",
      tr("发送快捷键", "Send shortcut"),
      tr(
        "始终可以用 Shift + Enter 换行。",
        "Shift + Enter always inserts a new line.",
      ),
      [
        ["enter", "Enter"],
        ["ctrl", "Ctrl + Enter"],
      ],
    ],
    [
      "design_preference",
      tr("设计偏好", "Design preference"),
      tr(
        "新方案优先采用主控模组或核心板。仅当模组无法满足硬性要求时，才考虑裸芯片并说明原因。仅用模组时禁止回退。",
        "New designs prefer controller modules or core boards. Use a bare chip only if modules cannot meet a hard requirement, with a reason. Modules only prohibits fallback.",
      ),
      [
        ["som_first", tr("SoM 优先（默认）", "SoM first (default)")],
        ["som_only", tr("仅用模组或核心板", "Modules or core boards only")],
        ["balanced", tr("自主权衡模组与裸芯片", "Balance modules and bare chips")],
      ],
    ],
    [
      "spacing", tr("实体按键间距偏好", "Button spacing"),
      tr("没有明确要求时供模型参考，可按用途调整。", "A fallback, not a constraint."),
      [["compact", tr("紧凑", "Compact")], ["balanced", tr("适中", "Balanced")], ["large", tr("宽松", "Wide")]],
    ],
    [
      "text",
      tr("对话字号", "Chat text size"),
      tr(
        "调整对话正文和输入框的文字大小。",
        "Applies to chat messages and the composer.",
      ),
      [
        ["small", tr("紧凑", "Small")],
        ["normal", tr("标准", "Default")],
        ["large", tr("大号", "Large")],
      ],
    ],
  ];
  const pane = $("#pane-general");
  pane.innerHTML =
    `<div class="pref-head"><h3>${tr("常规设置", "General")}</h3>${$("#welcome") || draft ? "" : `<button id="showWelcome" class="outline">${tr("欢迎引导", "Welcome tour")}</button>`}</div>` +
    controls
      .map(
        ([id, title, hint, options]) =>
          `<label class="general-field"><span><b>${title}</b><small>${hint}</small></span><select id="general-${id}" data-general="${id}">${options.map(([key, label]) => option(key, label, setup.general[id])).join("")}</select></label>`,
      )
      .join("") +
    `<details class="source-list"><summary>${tr("官方资料 · 始终启用", "Primary sources · always on")}</summary>
      <small>${tr("可离线查看已整理的要点。点击标题联网打开原文，器件身份与引脚以嘉立创实际查库为准。", "Notes are available offline. Open the original online by clicking its title. Verify device identity and pins in the live LCEDA library.")}</small>
      ${env.settings.primary_sources.map((doc) => `<p><a target="_blank" rel="noreferrer noopener" href="${esc(doc.url)}">${esc(doc.title)} ↗</a><small>${esc(doc.notes)}</small></p>`).join("")}
    </details>
    <label class="permission"><span><b>${tr("启用第三方资料", "Use third-party references")}</b>
      <small>${tr("用 easyeda-agent 补充选型与接线提示。厂商手册、设计指南和嘉立创资料始终优先。更改从下次任务生效。", "Use easyeda-agent for extra part and wiring hints. Manufacturer and LCEDA sources take priority. Applies to new tasks.")}</small></span>
      <input type="checkbox" id="general-third-party" data-general="third_party" ${checked(setup.general.third_party)}></label>`;
  const tour = pane.querySelector("#showWelcome");
  if (tour) tour.onclick = () => {
    modal.close();
    welcome(false);
  };
  pane.onchange = ({ target }) => {
    if (target.dataset.general)
      setup.general[target.dataset.general] = target.type === "checkbox" ? target.checked : target.value;
  };
}
function backModels() {
  $("#modelEditor").replaceChildren();
  $("#modelEditor").hidden = true;
  $("#modelList").hidden = false;
  $("#remember").disabled = !chosenModel();
  $("[data-act=apply]").textContent = tr("应用设置", "Apply");
  prefFeedback("");
}
function profileForm() {
  if ($("#modelEditor").hidden) return null;
  return {
    id: $("#modelEditor").dataset.id || null,
    model: $("#apiModel").value.trim(),
    label: $("#apiLabel").value.trim(),
    base_url: $("#apiBase").value.trim(),
    protocol: $("#apiFormat").value,
    ...($("#apiFormat").value === "llama" ? { thinking: $("#apiThinking").value } : {}),
    key: $("#apiKey").value,
  };
}
async function prefRequest(fn) {
  const controls = $all("#modal :is(input,button,select,textarea):enabled"),
    cancel = (e) => e.preventDefault();
  modal.addEventListener("cancel", cancel);
  controls.forEach((el) => (el.disabled = true));
  try {
    await fn();
  } catch (e) {
    prefFeedback(e.message, true);
  } finally {
    modal.removeEventListener("cancel", cancel);
    controls.forEach((el) => (el.disabled = false));
  }
}
function probe() {
  return prefRequest(async () => {
    prefFeedback(
      tr(
        "正在用固定需求验证方案结构，不发送你的输入或工程…",
        "Checking a fixed outline without your input or project…",
      ),
    );
    const result = await call("probe", {
      provider: chosenModel(),
      form: profileForm(),
    });
    prefFeedback(
      `${tr("连接通过，测试方案结构有效", "Connected · Test outline validated")} · ${result.model} · ${result.elapsed_ms} ms`,
    );
  });
}
function removeModel() {
  const b = $("[data-act=removeModel]");
  if (!b.dataset.confirm) {
    b.dataset.confirm = "yes";
    b.textContent = tr("确认删除", "Confirm delete");
    prefFeedback(
      tr(
        "再次点击将删除此连接并应用设置。",
        "Click again to delete this connection and apply settings.",
      ),
      true,
    );
    return;
  }
  return applyPrefs(null, $("#modelEditor").dataset.id);
}
async function applyPrefs(quick = null, remove = null) {
  const mode = quick || setup.mode;
  if (quick) hideModes(true);
  const provider = quick ? selected : chosenModel();
  const remember = quick ? !!env.settings.startup : $("#remember").checked;
  const form = quick || remove ? null : profileForm();
  const options = quick
    ? env.settings.options
    : { modes: setup.modes, general: setup.general, tools: setup.tools, controllers: setup.controllers, components: setup.components };
  const differs = (a, b) => JSON.stringify(a) !== JSON.stringify(b);
  if (!quick && form && (!form.base_url || !form.model)) {
    switchPage("models");
    $(!form.base_url ? "#apiBase" : "#apiModel").focus();
    return prefFeedback(
      tr(
        "请填写接口地址和模型 ID，或返回列表放弃这次编辑。",
        "Enter a URL and model ID or go back to discard this edit.",
      ),
      true,
    );
  }
  const changed =
    mode !== modeId ||
    provider !== selected ||
    !!form ||
    (remove && remove === selected) ||
    differs(options.modes[mode], policy()) ||
    differs(options.tools, env.settings.options.tools);
  const save = async () => {
    const prefs = await call("configure", {
      mode,
      provider,
      remember,
      form,
      remove,
      options: quick ? null : options,
      selection_tickets: quick ? [] : [...setup.adoptions.values()].map(item => item.selection_ticket),
      discard: changed ? draft?.ticket || null : null,
    });
    const providerChanged = prefs.selected !== selected || !!form;
    const redraw =
      changed ||
      differs(prefs.available, env.settings.available) ||
      differs(prefs.options.general, env.settings.options.general);
    const languageChanged =
      prefs.options.general.language !== env.settings.options.general.language;
    loadPreferences(prefs);
    if (!quick) {
      modal.close();
      $("#welcome")?.remove();
    }
    if (!redraw) return;
    if (
      changed &&
      (draft?.ticket || (providerChanged && draft && !draft.architecture))
    ) {
      const original = draft.text;
      dismiss();
      if (!words.value && original) words.value = original;
    }
    if (changed) $("#autoDraw").checked = false;
    renderFrame();
    if (!base || (languageChanged && current())) showCanvas();
    else tabs();
    renderChat();
    if (quick || (providerChanged && words.value)) focusInput();
  };
  if (!quick) return prefRequest(save);
  lock(true);
  try {
    await save();
  } finally {
    lock(false);
  }
}

function welcome(firstRun) {
  const page = document.createElement("section");
  page.id = "welcome";
  page.setAttribute("aria-labelledby", "welcomeTitle");
  const roles = [
    ["teach", tr("学生 / 初学者", "Student or beginner"), tr("我想看懂电路，边做边学。", "Explain the circuit as we build.")],
    ["standard", tr("创客 / 爱好者", "Maker or hobbyist"), tr("我想把日常想法做成实物。", "Turn my idea into a working device.")],
    ["pro", tr("硬件工程师", "Hardware engineer"), tr("我需要核对接口、供电和尺寸。", "Check interfaces, power and dimensions.")],
    ["super", tr("产品负责人", "Product lead"), tr("我给出目标，让助手规划并复核。", "Plan and review a design from my goals.")],
  ];
  page.innerHTML = `<div class="welcome-card">
    <h1 id="welcomeTitle">${tr("欢迎使用 ALECE", "Welcome to ALECE")}</h1>
    <p>${tr("选择最符合你的身份，我们会为你匹配工作模式。之后可以随时切换。", "Pick the role that fits you best. You can change modes anytime.")}</p>
    <fieldset><legend>${tr("你的身份", "Your role")}</legend>
    <div class="welcome-roles">${roles.map(([id, title, hint]) => `
      <label><input type="radio" name="welcome-role" value="${id}">${ic(styles[id].icon)}
        <span><strong>${title}</strong><small>${hint}</small></span></label>`).join("")}</div>
    </fieldset>
    <div class="welcome-match" role="status">${tr("选择身份后，在这里查看推荐模式。", "Choose a role to see your recommended mode.")}</div>
    <h2>${tr("连接模型", "Connect a model")}</h2>
    <p>${tr("生成方案需要模型。也可以先浏览工作台，稍后在「设置 → 模型接入」中添加。", "A model is needed to generate designs. You can explore first and connect one later in Settings → Models.")}</p>
    <div class="actions">${firstRun ? "" : `<button id="exitWelcome">${tr("返回工作台", "Back")}</button>`}<span class="spacer"></span>
      <button id="skipModel" class="outline" disabled>${selected ? tr("沿用当前模型", "Keep current model") : tr("暂时跳过", "Skip for now")}</button>
      <button id="addModel" class="primary" disabled>${ic("plus")}${tr("添加模型", "Add model")}</button>
    </div></div>`;
  $(".workspace").before(page);
  const add = $("#addModel"), skip = $("#skipModel"), back = $("#exitWelcome");
  const role = () => page.querySelector(":checked").value;
  page.onchange = () => {
    const match = styleFor(role());
    page.querySelector(".welcome-match").innerHTML = `<b>${match.name}</b> ${match.detail}`;
    add.disabled = skip.disabled = false;
  };
  if (back) back.onclick = () => page.remove();
  add.onclick = () => {
    settings(false, "models", role());
    editModel();
    $("#remember").checked = true;
  };
  skip.onclick = async () => {
    page.inert = true;
    try {
      await applyPrefs(role());
      page.remove();
      focusInput();
    } catch (e) {
      page.inert = false;
      notice(e.message);
    }
  };
  page.querySelector("input").focus({ preventScroll: true });
}
