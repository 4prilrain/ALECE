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
    detail: "用日常语言说出想法，只需决定想要的效果。",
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
let workMode = "standard";
function loadPreferences(prefs) {
  env.settings = prefs;
  for (const item of prefs.profiles) names[item.id] = item.label;
  workMode = Object.hasOwn(styles, prefs.mode) ? prefs.mode : "standard";
  const id = Object.hasOwn(prefs, "selected") ? prefs.selected : prefs.startup;
  selected =
    env.providers[id] === true || prefs.profiles.some((r) => r.id === id)
      ? id
      : null;
}
function modeToggle() {
  const m = styles[workMode],
    button = $("#workMode");
  button.innerHTML = ic(m.icon) + m.name + ic("chev");
  button.dataset.mode = workMode;
  button.setAttribute("aria-label", `工作模式：${m.name}`);
  button.title = m.detail;
}
function hideModes(focus = false) {
  $("#modeList").hidden = true;
  $("#workMode").setAttribute("aria-expanded", "false");
  if (focus) $("#workMode").focus();
}
function showModes() {
  const menu = $("#modeList");
  if (!menu.hidden) return hideModes(true);
  menu.innerHTML = Object.entries(styles)
    .map(
      ([k, m]) =>
        `<button type="button" role="menuitemradio" aria-checked="${workMode === k}" data-act="chooseMode" data-value="${k}">${ic(m.icon)}<span><b>${m.name}</b><small>${m.brief}</small></span>${workMode === k ? ic("check") : ""}</button>`,
    )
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
function settings(forDesign = false) {
  hideModes();
  const modes = Object.entries(styles)
    .map(
      ([id, m]) =>
        `<label class="work-choice" data-style="${id}"><input type="radio" name="work-mode" value="${id}" ${id === workMode ? "checked" : ""}/>${ic(m.icon)}<span><b>${m.name}</b><small>${m.detail}</small></span></label>`,
    )
    .join("");
  const opts = [
    ...env.settings.profiles,
    ...Object.keys(env.providers)
      .filter((id) => env.providers[id])
      .map((id) => ({
        id,
        label: names[id],
        sub: `${id === "micu" ? "Micu" : "DeepSeek"} · 环境变量已配置`,
      })),
  ];
  const rows = opts
    .map(
      (p) =>
        `<div class="model-row"><label><input type="radio" name="provider" value="${p.id}" ${p.id === selected ? "checked" : ""}><span><b>${esc(p.label)}</b><small>${esc(p.sub || `${p.model} · ${new URL(p.base_url).host}`)}</small></span></label>${p.base_url ? iconBtn("editModel", "编辑连接", "pen", p.id) : ""}</div>`,
    )
    .join("");
  dialog(
    `${ic("settings")} 工作台设置`,
    `
    <div class="preferences">
    <section class="work-panel"><div class="pref-head"><h3>工作模式</h3><span class="trace-line"></span></div>
    <div role="radiogroup" aria-label="工作模式" class="work-choices">${modes}</div>
    <div class="device-status"><b>本机工具</b><span>${ic("board")}嘉立创 EDA <i class="${env.eda ? "ok" : ""}">${env.eda ? "已找到 CLI" : "未找到"}</i></span><span>${ic("cube")}FreeCAD <i class="${env.freecad ? "ok" : ""}">${env.freecad ? "已找到 Python" : "未配置"}</i></span>
    <details><summary>接入与验证</summary>将 lceda-pro.exe 所在目录加入 Path。将 ALECE_FREECAD_PYTHON 指向 FreeCAD 自带的 python.exe，也可使用 CODEX_FREECAD_PYTHON。重启后，在专业或超能模式打开已核对的 PCB，选择「导出板框 STEP」。找到程序不代表运行验证通过。</details></div></section>
    <section class="model-panel"><div id="modelList"><div class="pref-head"><h3>${rows ? "模型快捷切换" : "连接模型"}</h3>${rows ? btn("editModel", ic("plus") + "添加模型", "link") : '<span class="trace-line"></span>'}</div>
    ${
      rows
        ? `<div role="radiogroup" aria-label="当前模型" id="models">${rows}</div>
    <div class="probe-row">${btn("probe", "测试连接", "outline")}<small>发送 1 次测试，可能计费</small></div>`
        : `<div class="model-empty"><b>添加第一个模型</b><p>准备好服务商提供的接口地址、模型 ID 和 API Key，即可开始设计。</p>${btn("editModel", ic("plus") + "添加模型", "primary")}</div>`
    }
    <details class="disclosure"><summary>模型、费用与数据</summary>支持 OpenAI 兼容的 Chat Completions 和 Responses。切换不发送内容。请求会包含需求、追问和补充，必要时包括原版规格、候选接线和板尺寸，不上传整个工程。普通预览最多 4 次请求，超能模式最多 5 次，查找器件另计。测试仅发固定 JSON，不带工程。</details>
    <details class="disclosure"><summary>使用已有环境变量</summary>设置 ALECE_DEEPSEEK_API_KEY 或 ALECE_MICU_API_KEY 后重启工作台。也可直接点「添加模型」，不需要设置环境变量。</details></div>
    <div id="modelEditor" hidden></div>
    <label class="remember"><input type="checkbox" id="remember" ${env.settings.startup ? "checked" : ""}/>下次启动沿用所选模型</label>
    <div id="prefFeedback" role="status"></div></section></div>
    <div class="pref-foot"><small id="prefNote">${forDesign ? "尚未发送。已保留输入，选好模型后请再次发送。" : "切换后保留对话与输入，待确认图纸需重新预览。"}</small><span class="spacer"></span>${btn("close", "取消")}${btn("apply", "应用设置", "primary")}</div>`,
    "settings-dialog",
  );
  const choose = () => {
    if ($("#models"))
      $("#modelList [data-act=probe]").disabled = !chosenModel();
    $("#remember").disabled = !chosenModel();
    prefFeedback("");
  };
  if ($("#models")) $("#models").onchange = choose;
  choose();
  if (env.settings.warning) prefFeedback(env.settings.warning, true);
  $(".preferences").addEventListener("input", () => prefFeedback(""));
  modal.addEventListener(
    "close",
    () => {
      if ($("#apiKey")) $("#apiKey").value = "";
    },
    { once: true },
  );
}
const chosenModel = () => $("#models input:checked")?.value ?? null;
function prefFeedback(text, failed = false) {
  const line = $("#prefFeedback");
  if (!line) return;
  line.textContent = text;
  line.classList.toggle("failed", failed);
}
function editModel(id) {
  const row = env.settings.profiles.find((x) => x.id === id);
  const editor = $("#modelEditor");
  editor.dataset.id = id || "";
  editor.hidden = false;
  $("#modelList").hidden = true;
  $("#remember").disabled = false;
  editor.innerHTML = `<div class="pref-head"><h3>${row ? "编辑" : "添加"}模型</h3>${btn("backModels", "返回列表", "link")}</div>
  <label>接口格式<select id="apiFormat"><option value="chat">OpenAI 兼容 · Chat Completions</option><option value="responses">OpenAI 兼容 · Responses</option><option value="llama">本机 llama.cpp · 结构化输出（关闭思考）</option></select></label>
  <small id="llamaHelp" hidden>用于本机运行的模型。服务需支持 JSON Schema；按模板请求关闭思考，不会自动改用其他模型。</small>
  <label>连接名称 <small>选填</small><input id="apiLabel" autocomplete="off" maxlength="100" placeholder="例如：实验室模型"/></label>
  <label>Base URL<input type="url" id="apiBase" spellcheck="false" autocomplete="off" placeholder="https://api.example.com/v1" maxlength="320"/></label>
  <label>模型 ID<input id="apiModel" spellcheck="false" autocomplete="off" placeholder="服务商提供的模型名" maxlength="160"/></label>
  <label>API Key<input type="password" id="apiKey" autocomplete="new-password" spellcheck="false" maxlength="1024" placeholder="${row ? "留空保留原密钥，换地址或协议请重填" : "本机回环服务可留空"}"/></label>
  <small>密钥由 Windows 当前用户加密保存，不写入工程。远程仅支持 HTTPS。</small>
  <div class="probe-row">${btn("probe", "测试连接", "outline")}<small>1 次请求，可能计费</small>${row ? btn("removeModel", "删除连接", "danger") : ""}</div>`;
  if (row) {
    $("#apiFormat").value = row.protocol;
    $("#apiBase").value = row.base_url;
    $("#apiLabel").value = row.label;
    $("#apiModel").value = row.model;
  }
  const format = $("#apiFormat");
  const explainFormat = () => {
    const local = format.value === "llama";
    $("#llamaHelp").hidden = !local;
    $("#apiBase").placeholder = local
      ? "http://127.0.0.1:8080/v1"
      : "https://api.example.com/v1";
  };
  format.addEventListener("change", explainFormat);
  explainFormat();
  $("[data-act=apply]").textContent = "保存并选用";
  prefFeedback("");
  $("#apiLabel").focus();
}
function backModels() {
  $("#modelEditor").replaceChildren();
  $("#modelEditor").hidden = true;
  $("#modelList").hidden = false;
  $("#remember").disabled = !chosenModel();
  $("[data-act=apply]").textContent = "应用设置";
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
    key: $("#apiKey").value,
  };
}
async function prefRequest(fn) {
  const controls = $all("#modal :is(input,button,select):enabled"),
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
    prefFeedback("正在验证 JSON 响应，不发送工程…");
    const result = await call("probe", {
      provider: chosenModel(),
      form: profileForm(),
    });
    prefFeedback(`连接通过 · ${result.model} · ${result.elapsed_ms} ms`);
  });
}
function removeModel() {
  const b = $("[data-act=removeModel]");
  if (!b.dataset.confirm) {
    b.dataset.confirm = "yes";
    b.textContent = "确认删除";
    prefFeedback("再次点击将删除此连接并应用设置。", true);
    return;
  }
  return applyPrefs(null, $("#modelEditor").dataset.id);
}
async function applyPrefs(quick = null, remove = null) {
  const mode = quick || $("input[name=work-mode]:checked").value;
  if (quick) hideModes(true);
  const provider = quick ? selected : chosenModel();
  const remember = quick ? !!env.settings.startup : $("#remember").checked;
  const form = quick || remove ? null : profileForm();
  const changed =
    mode !== workMode ||
    provider !== selected ||
    !!form ||
    (!!remove && remove === selected);
  const save = async () => {
    const persist =
      changed ||
      (remember ? provider : null) !== env.settings.startup ||
      remove;
    const prefs = persist
      ? await call("configure", {
          mode,
          provider,
          remember,
          form,
          remove,
          discard: changed ? draft?.ticket || null : null,
        })
      : { ...env.settings, selected: provider };
    const providerChanged = prefs.selected !== selected || !!form;
    loadPreferences(prefs);
    if (!quick) modal.close();
    if (!changed) return;
    if (draft?.ticket || (providerChanged && draft && !draft.architecture)) {
      const original = draft.text;
      dismiss();
      if (!words.value && original) words.value = original;
    }
    $("#autoDraw").checked = false;
    renderFrame();
    if (!base) showCanvas();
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
