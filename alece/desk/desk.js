"use strict";
const $ = (s) => document.querySelector(s);
const key = location.hash.slice(1) || sessionStorage.getItem("desk");
if (location.hash) {
  sessionStorage.setItem("desk", key);
  history.replaceState(null, "", "/");
}
const words = $("#words"),
  modal = $("#modal"),
  error = $("#error");
const esc = (s) =>
  String(s).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const ic = (id) =>
  `<svg class="ic" aria-hidden="true"><use href="#${id}"/></svg>`;
const btn = (act, text, cls = "", value = "") =>
  `<button type="button" class="${cls}" data-act="${act}" data-value="${esc(value)}">${text}</button>`;

const names = {
  deepseek: "DeepSeek Flash",
};
const device = (light) =>
  `<svg class="device" aria-hidden="true" viewBox="0 0 190 128"><use href="#device"/>${light ? '<use href="#sensor"/>' : ""}</svg>`;
const identify = (id) => {
  const [, day, time] = id.split("-");
  return day && time
    ? `${day.slice(0, 4)}.${day.slice(4, 6)}.${day.slice(6)}  ${time.slice(0, 2)}:${time.slice(2, 4)}:${time.slice(4)}`
    : "本地版本";
};
function notice(text) {
  clearTimeout(alertTimer);
  error.textContent = text;
  error.hidden = false;
  alertTimer = setTimeout(() => (error.hidden = true), 7500);
}
function isLoopback(base) {
  try {
    return ["127.0.0.1", "localhost", "[::1]"].includes(new URL(base).hostname);
  } catch {
    return false;
  }
}
function localModel() {
  return isLoopback(env?.settings.profiles.find(p => p.id === selected)?.base_url);
}
async function call(op, params = {}) {
  if (op === "start") params = { live: $("#liveDrawing").checked, ...params };
  // A brief disconnect after drawing began must not cause another write or
  // model call. Only the following local, read-only queries may be repeated.
  const waits = ["progress", "result", "home"].includes(op)
    ? [500, 1200, 2500, 5000, 8000]
    : [];
  for (let i = 0; ; ++i) {
    try {
      return await requestOnce(op, params);
    } catch (error) {
      if (!error.disconnected || i >= waits.length) throw error;
      const status = $("#status p");
      if (status) status.textContent = "正在恢复本机连接，只查询原任务进度，不会重复提交。";
      await new Promise(resolve => setTimeout(resolve, waits[i]));
    }
  }
}
async function requestOnce(op, params) {
  let data;
  const catalog = (op === "prepare_study" && params.controls) || op === "prepare_system" || op === "plan_design" || op === "select_parts" || op === "find_parts" || op === "check_io" || (op === 'preview' && params.auto_draw);
  const profile = op === "preview" && env.settings.profiles.find((p) => p.id === params.provider);
  const previewSeconds = profile && isLoopback(profile.base_url) ? 235 : 90;
  // A server thread can run out of memory before sending headers. A pending
  // fetch would otherwise strand the view even after the editor has closed.
  // Only bound these read-only queries. Never time out and replay a write.
  const readMs = op === "progress" ? 12000 : (op === "home" || op === "result") ? 120000 : 0;
  const controller = catalog || op === "preview" || readMs ? new AbortController() : null;
  const timeout = controller
    ? setTimeout(() => controller.abort(), readMs || (catalog ? 360000 : previewSeconds * 1000))
    : null;
  try {
    const r = await fetch("/api/" + op, {
      method: "POST",
      signal: controller?.signal,
      headers: { "X-ALECE": key, "Content-Type": "application/json" },
      body: JSON.stringify(params),
    });
    data = await r.json();
  } catch {
    if (controller?.signal.aborted && !readMs)
      throw Error(
        catalog
          ? "等待器件库超时。请先核对 EDA 会话，未自动重试。"
          : `等待预览超过 ${previewSeconds} 秒，已停止等待。输入已保留，未发起绘图。`,
      );
    const failure = Error("工作台连接已断开。请重新打开，在“本地版本”检查保存状态。");
    failure.disconnected = true;
    throw failure;
  } finally {
    if (timeout) clearTimeout(timeout);
  }
  if (data.error) {
    const failure = Error(data.error);
    if (op === "preview" && data.partial) failure.partial = data.partial;
    throw failure;
  }
  return data;
}
function dialog(title, body, cls = "") {
  modal.className = cls;
  modal.innerHTML = `<div class="sectionHead"><h2 id="dialogTitle">${title}</h2><button class="plain" aria-label="${tr("关闭", "Close")}" data-act="close">${ic("close")}</button></div>${body}`;
  modal.showModal();
}
let env,
  viewed = null,
  base = null,
  tab = "map",
  selected = null,
  zoom,
  alertTimer;
let busy = false,
  building = false,
  draft = null,
  turns = [],
  picked = null;
const buffers = new Map(); // Only unsent text, scoped to the open window and version.
const $all = (s) => Array.from(document.querySelectorAll(s));
const iconBtn = (a, title, symbol, v = "") =>
  `<button class="icon" title="${title}" aria-label="${title}" data-act="${a}" data-value="${esc(v)}">${ic(symbol)}</button>`;
const versionName = identify;
const current = () => viewed?.state === "review";
function renderFrame() {
  const ready = current(),
    p = viewed?.proposal,
    eda = env.eda;
  $("#crumb").innerHTML =
    `${ic("folder")}<b>${!base && !draft ? tr("设计草案", "Design draft") : esc(projectNames[viewed?.kind || (draft?.fabrication ? "fab" : draft?.placement?.routed ? "route" : draft?.placement ? "layout" : draft?.pad_review ? "pads" : draft?.active_sheet ? "sheet" : draft?.kind) || (base ? "station" : "idea")] || "本地工程")}</b><span class="slash">/</span><span>${base || draft?.id ? esc(versionName(base || draft.id)) : tr("新建工程", "New project")}</span>`;
  $("#directory").hidden = !base;
  $("#directory").disabled = building;
  $("#projects").innerHTML = ` <h2>${tr("本地版本", "Local versions")}<span>${env.items.length}</span></h2>
 ${env.items.map((it) => btn("open", `${ic(it.revision ? "branch" : "board")}<span>${esc(it.label)}<small>${esc(projectNames[it.kind] || "本地工程")} · ${identify(it.id).slice(5)}</small></span>`, "history" + (it.id === (base || draft?.id) ? " chosen" : ""), it.id)).join("") || `<p class="empty-list">${tr("新版本将保存在本机。", "New versions are saved locally.")}</p>`}`;
  $("#spec").innerHTML = ready
    ? `<h2>${ic("stack")} ${tr("电路板参数", "Board details")}</h2><dl>${[
        [tr("尺寸", "Size"), p.board_mm.join(" × ") + " mm"],
        [tr("层数", "Layers"), p.layers + tr(" 层", "")],
        [tr("元件", "Parts"), p.parts + tr(" 件", "")],
        [tr("网络", "Nets"), viewed.board.checks.nets + tr(" 个", "")],
      ]
        .map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`)
        .join("")}</dl>`
    : "";
  $("#statusbar").innerHTML =
    `<span>${ic("desk")}${tr("本机运行","Local")}</span><button data-act="settings" data-value="tools" class="${eda ? "" : "warn"}"><i></i>${eda ? tr("已找到嘉立创 EDA","LCEDA found") : tr("未找到 EDA · 查看设置","Connect LCEDA")}</button>
 <div class="spacer"></div>${ready ? `<button class="review-status" data-act="tab" data-value="checks">${ic("inspect")}${viewed.kind === "interface" ? tr("仅子板已核对", "Sub-board checked") : tr("设计已核对", "Design checked")}</button>` : ""}<span class="warn">${ic("note")}${draft?.study ? tr("工程初版 · 待评审", "Draft · Review pending") : ready ? tr("实物待验证","Prototype pending") : tr("本地设计", "Local design")}</span><span class="version">DEV 17.5 ${ic("ground")}</span>`;
  modeToggle();
  const channel = $(".agent-head span");
  channel.textContent = selected ? names[selected] : tr("设计助手 · 未选模型", "Assistant · No model");
  channel.title = selected
    ? tr(`当前模型：${names[selected]}。可在工作台设置中切换。`, `Current model: ${names[selected]}. Switch in Settings.`)
    : tr("请在工作台设置中选择或添加模型。", "Choose a model in Settings.");
  document.title = `${base ? versionName(base) : tr("新建工程", "New project")} · ALECE`;
}
function lock(on) {
  busy = on;
  for (const b of $all(
    "#projects button,#canvas .route,[data-act=prepareFab],[data-act=prepareRoute],[data-act=prepareLayout],[data-act=boardStudy],[data-act=boardCheck],[data-act=measureDialog],[data-act=checkIO],[data-act=peerDialog],[data-act=compose],[data-act=correct],[data-act=new],[data-act=refresh],#compose button,#autoDraw,[data-act=reset],[data-act=settings],#log button:not([data-act=tab]),#log input,[data-act=explain]",
  ))
    b.disabled = on;
  if (!on && $("#start")) {
    if (draft?.product) $("#start").disabled = !env.eda || !!words.value.trim();
    else if (moduleType(draft)) $("#start").disabled = !env.eda;
    else updateOptions();
  }
  words.readOnly = on;
  if (on) hideModes();
  $("#log").setAttribute("aria-busy", on);
}
function showAgent() {
  document.body.classList.remove("hide-agent", "focus");
}
function focusInput() {
  showAgent();
  words.focus();
  words.setSelectionRange(words.value.length, words.value.length);
}
const views = {
  map: ["board", "PCB 布局"],
  schematic: ["schematic", "原理图"],
  bom: ["table", "物料表"],
  checks: ["inspect", "检查"],
};
function tabs() {
  const active = tab === "layout" ? "map" : tab;
  $("#tabs").innerHTML =
    (current()
      ? Object.entries(views)
          .map(([k, [i, title]]) =>
            btn("tab", ic(i) + tr(title, {map:"PCB layout", schematic:"Schematic",bom:"BOM",checks:"Checks"}[k]), k === active ? "active" : "", k),
          )
          .join("")
      : `<span class="active">${ic("pen")}${base ? "工程状态" : draft?.study ? "嘉立创工程" : draft?.fabrication ? "制造预检" : draft?.placement?.routed ? "PCB 布线" : draft?.placement ? "PCB 布局" : draft?.pad_review ? "焊盘核对" : draft?.active_sheet ? "原理图" : tr("设计草案", "Design draft")}</span>`) +
    `<div class="spacer"></div>${iconBtn("expand", tr("切换专注视图", "Toggle focus view"), "expand")}`;
  for (const b of $all("#tabs [data-act=tab]"))
    b.setAttribute("aria-pressed", b.dataset.value === active);
}
function showCanvas() {
  tabs();
  zoom = null;
  const el = $("#canvas");
  el.className = tab;
  el.scrollTop = 0;
  if (!current()) {
    if (base) {
      el.innerHTML = `<div class="blank">${ic("note")}<h3>${viewed?.state === "loading" ? "正在重新核对工程…" : "此版本需要检查"}</h3><p>${esc(viewed?.message || "")}</p></div>`;
      return;
    }
    el.className = "design-desk";
    el.innerHTML = projectCanvas(draft);
    if (draft?.study || draft?.product && draft.pages) {
      const img=$('#studyPreview');
      zoom = nativePreview(img);
      for (const page of $all(".native-view [data-act=studyPage]"))
        page.setAttribute("aria-pressed",page.dataset.value === "0");
    }
    if (draft?.pad_review) mountPads(draft.pad_review, draft.io_trial);
    return;
  }
  if (tab === "bom") return materials(el);
  if (tab === "checks") return checks(el);
  const map = tab === "map",
    pcb = tab !== "schematic";
  el.innerHTML = `<div class="plot-head">${pcb ? `<div class="switch">${btn("tab", tr("元件示意", "Parts"), map ? "active" : "", "map")}${btn("tab", tr("EDA 原图", "EDA view"), !map ? "active" : "", "layout")}</div>` : `<span>${tr("嘉立创 EDA · 原理图原图", "LCEDA · Schematic")}</span>`}<div class="spacer"></div><span class="readonly" id="map-state">${ic("trace")} ${tr("当前版本 · 只读", "Read only")}</span></div>
 <div id="port" tabindex="0" aria-label="图纸。滚轮缩放，放大后拖动。键盘可用加减号、方向键和数字 0。">${map ? boardMap(viewed) : `<img id="drawing" draggable="false" alt="${pcb ? "电路板" : "原理图"}原图"/>`}</div>
 <div class="plot-foot"><span class="hint">${map ? tr("点选元件查看物料", "Select a part for details") : tr("放大后可拖动图纸", "Zoom in to pan")}</span><div class="spacer"></div><div class="scale-tools">${iconBtn("zoom", "缩小", "minus", 0.8)}<button data-act="zoom" data-value="0" id="zoom-label" title="按窗口适配为 100%"></button>${iconBtn("zoom", "放大", "plus", 1.25)}${iconBtn("zoom", "适应窗口", "fit", 0)}</div></div>
 <div id="part-info" hidden></div>`;
  if (!map) $("#drawing").src = viewed[tab];
  zoom = viewport($("#port"), pickPart);
  if (map && picked) pickPart(picked);
  if (map) drawChanges();
}
function switchView(k) {
  if (!current() || (!views[k] && k !== "layout")) return;
  if (tab !== k) {
    tab = k;
    showCanvas();
  }
}
function pickPart(ref) {
  if (tab !== "map") return;
  const info = $("#part-info"),
    item = viewed.materials.find((m) => m.refs.includes(ref));
  picked = item ? ref : null;
  for (const node of $all(".part"))
    node.classList.toggle("selected", node.dataset.ref === picked);
  info.hidden = !item;
  if (!item) {
    info.replaceChildren();
    return;
  }
  info.innerHTML = `${ic("chip")}<b>${esc(ref)}</b><span>${esc(item.value)}<small>${item.model !== item.value ? esc(item.model) + " · " : ""}${esc(item.code)}</small></span><div class="spacer"></div>${btn("explain", "问 ALECE " + ic("arrow"), "", ref)}${iconBtn("tab", "转到物料表", "table", "bom")}${iconBtn("unpick", "取消选择", "close")}`;
}
function materials(el) {
  el.innerHTML = `<div class="report"><h2>电路板物料表 <small>${viewed.proposal.parts} 件</small></h2><p>按位号定位元件 · 不含外接模块与转接线，尚未查价。</p>
 <table><thead><tr><th>规格 / 型号</th><th>位号</th><th>立创编号</th><th>数量</th></tr></thead><tbody>${viewed.materials.map((m) => `<tr class="${m.refs.includes(picked) ? "target" : ""}"><td>${esc(m.value)}<small>${esc(m.model)}</small></td><td>${m.refs.map((ref) => btn("part", esc(ref), ref === picked ? "active" : "", ref)).join("")}</td><td>${esc(m.code)}</td><td>${m.refs.length}</td></tr>`).join("")}</tbody></table></div>`;
  el.querySelector("tr.target")?.scrollIntoView({ block: "center" });
}
function delta(changes) {
  return [
    ["added", "增加", "＋"],
    ["removed", "移除", "−"],
    ["kept", "保留", "＝"],
  ]
    .map(([k, t, glyph]) =>
      changes[k].length
        ? `<div class="change ${k}"><b>${glyph} ${t}</b>${changes[k].map(esc).join("、")}</div>`
        : "",
    )
    .join("");
}
function checks(el) {
  if (moduleType(viewed)) return moduleChecks(el, viewed);
  const r = viewed,
    p = r.proposal,
    c = r.board.checks;
  el.innerHTML = `<div class="report"><h2>设计检查</h2><p class="caution">${esc(r.message)}</p>
 <h3>嘉立创 EDA 回读</h3><dl>${[
   ["设计规则问题 (DRC)", c.drc],
   ["未连接的飞线", c.ratlines],
   ["走线段", c.traces],
   ["过孔", c.vias],
   ["网络", c.nets],
   ["主板元件", p.parts],
 ]
   .map(([t, n]) => `<div><dt>${t}</dt><dd>${Number(n)}</dd></div>`)
   .join("")}</dl>
 <h3>${r.revision ? "本次改动" : "工程功能"}</h3>${delta(r.changes)}
 <p>外接模块：${p.modules.map(esc).join("、")}<br>另备：${p.extras.map(esc).join("、")}。</p>
 <p>预留电流 ${p.allocated_ma} / ${p.limit_ma} mA（非实测）。USB-C 只供电，不含固件。未查价。</p>
 <h3>还需要人工确认</h3><ul>${r.pending.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
 <details><summary>图纸和数据来源</summary><p>元件示意按重新打开的工程绘制。位置、走线和过孔来自回读，器件外形、焊盘形状与颜色为示意，不显示内层铺铜。请以 EDA 原图和可编辑工程为准。</p><p>物料来自独立副本的装配核对。工程目录中的 core/execution/project 保存可编辑工程，修改前请另存副本。</p></details></div>`;
}

function presets() {
  if (viewed?.can_resume) return btn("resumeIdea", ic("pen") + "回到整机方案");
  if (moduleType(viewed)) {
    // A revision's last command (e.g. swap) must not be applied a second time.
    const values = viewed.proposal?.functions;
    let text = viewed.description;
    if (values && viewed.source) {
      if (viewed.kind === "keys") text = values.length + "键控制台，从左到右是" + values.join("、");
      if (viewed.kind === "bus") text = values.length + "口I2C扩展板，接" + values.join("、");
      if (viewed.kind === "chain") text = values.join("→");
    }
    return btn("fill", ic("pen") + "改写当前规格", "", text);
  }
  return "";
}
const agentLabel = () =>
  `<div class="speaker"><img src="/logo.svg" alt=""/>ALECE</div>`;
const question = (text) => `<div class="user">${esc(text)}</div>`;
function intro() {
  if (base && !current())
    return `<p>${esc(viewed?.message || "正在核对版本。")}</p><p>可切换其他版本或新建工程。</p>`;
  if (!base) {
    const text = {
      tune: "打开已有工程或草案，直接告诉我要改哪里。我会保留未涉及的条件，先给你看改动，再由你确认是否生成新版本。",
      standard: "没做过电路也没关系。告诉我想要的效果，我会优先找能搭配的模块，再说明底板怎么供电、怎么接。",
      pro: "请说明整板目标和关键约束。我会核对器件、电源域和回流路径。没有指定层数时，我会按电路需要选层并说明理由。",
      super: allowed("auto")
        ? "一句话生成硬件！我会自行处理可逆的工程取舍，远程最多请求 5 次，本机最多 7 次。确认关键条件后，支持的设计可自动生成独立副本，不会下单。"
        : "我会自行规划和复核方案，需要绘制时再请你确认。",
    }[workMode];
    return (
      agentLabel() +
      `<p>${allowed("draw") ? tr(text, policyDetail(policy())) : policyDetail(policy())}</p>` +
      (!selected ? `<small>${tr("发送前，请先在设置中选择或添加模型。", "Choose or add a model in Settings before sending.")}</small>` : "")
    );
  }
  if (moduleType(viewed)) return moduleIntro(viewed);
  const {
    proposal: p,
    board: { checks: c },
  } = viewed;
  return `<div class="record"><span>生成时的需求</span></div>${question(viewed.description)}
 ${agentLabel()}<p>${viewed.revision ? "改版后，" : "这版用"}小屏幕显示温湿度${p.features.light ? "和光照" : ""}。${p.features.serial ? "已预留调试串口，连接电脑需要另配转换器。" : ""}USB-C 只供电。</p>
 ${viewed.impact ? impactSummary(viewed.impact, true) : viewed.revision ? delta(viewed.changes) + "<small>没有找到可核对的原版，仅显示当时确认的功能。</small>" : ""}
 <div class="audit"><button data-act="tab" data-value="checks">${ic("check")}<span>核对原理图与 PCB<small>DRC ${c.drc} 项 · 飞线 ${c.ratlines} 条</small></span>${ic("arrow")}</button>
 <button data-act="tab" data-value="bom">${ic("check")}<span>核对主板物料<small>${viewed.materials.length} 种 · 共 ${p.parts} 件</small></span>${ic("arrow")}</button></div>
 <p class="audit-note">未含固件，实物还没验证。${btn("tab", "查看待办", "link", "checks")}</p>
 ${workMode === "tune" ? "" : "<p>要改什么？我会先列出差异，保留原版。</p>"}`;
}
function awaitingDetail() {
  return draft?.state === "clarify" && !!(draft.intake || draft.question?.options?.length);
}
function renderChat() {
  const log = $("#log");
  log.innerHTML =
    intro() +
    (current() ? modeSheet(viewed) : "") +
    turns
      .map(
        (turn) =>
          `<section class="turn">${turn.text ? question(turn.text) : ""}${agentLabel()}${turn.reply}</section>`,
      )
      .join("") +
    '<div id="next"></div>';
  $("#compose").hidden = building || !!(base && !current());
  $("#presets").innerHTML = building || (base && !current()) ? "" : presets();
  words.placeholder = viewed?.can_resume
    ? "要补充原需求，请先点「回到整机方案」"
    : base
    ? viewed?.kind === "circuit"
      ? "描述要修改的接线或功能"
      : moduleType(viewed)
        ? "输入完整的新配置，或改写当前规格"
        : "描述想改的地方…"
    : "说说你想做什么，细节可以之后补充…";
  if (draft?.state === "confirm" && words.value.trim()) {
    $("#next").textContent = "发送新需求会重新预览。清空输入框可返回待确认方案。";
  } else if (
    draft?.kind === "product" || moduleType(draft) ||
    draft?.state === "concept" ||
    draft?.state === "separate"
  )
    $("#next").innerHTML = projectNext(draft);
  else if (!draft && !base && turns.at(-1)?.canSaveNote)
    $("#next").innerHTML =
      (turns.at(-1).partial
        ? (selected && env.eda ? btn('designWords','直接按原话设计 PCB','primary') : '') + btn("recoverInterface", "仅按原话预览信号子板", "outline")
        : "") +
      btn("saveNote", "把输入框里的想法存到本机", "outline");
  else if (draft?.state === "confirm") plan();
  else if (awaitingDetail()) {
    const choices = draft.question.options.map((answer, i) =>
      btn("pickDetail", esc(answer), "outline", i),
    );
    $("#next").innerHTML = `<div class="actions">${choices.join("")}</div>` +
      (draft.intake && selected && env.eda ? btn('designWords', '直接按原话设计 PCB', 'primary') : '') +
      (draft.intake ? btn("saveNote", "保存原话与补充", "outline") : "") +
      (draft.prior ? btn("restorePrior", "返回上版方案", "link") +
        btn("retryBrief", "按完整底稿重新规划", "outline") +
        "<small>重新规划会请求模型，可能计费。</small>" : "");
    $("#presets").innerHTML = btn("detach", ic("pen") + "另写一条独立需求");
    words.placeholder = "直接回答，或选一句再修改。按发送继续…";
  } else if (draft?.question?.choices?.length)
    $("#next").innerHTML =
      `<div class="actions">${btn("answer", "需要", "primary", "yes")}${btn("answer", "不需要", "outline", "no")}</div>`;
  if (draft?.architecture || draft?.kind === "product") {
    $("#presets").innerHTML = btn("detach", ic("pen") + "另写一条独立需求");
    words.placeholder = !selected
      ? "选择模型后可继续本方案"
      : "直接回答或补充条件，将保留上文…";
  }
  if (draft?.focus) {
    const choices = draft.focus.options.map((answer, i) =>
      btn("pickDetail", esc(answer), "outline", i),
    );
    $("#next").insertAdjacentHTML("afterbegin", `<div class="actions">${choices.join("")}</div>`);
  }
  if (draft) $("#next").insertAdjacentHTML("afterbegin", modeSheet(draft));
  if (!draft && !base)
    words.placeholder = {
      standard: tr("描述想做的功能，已有模块也可以一起告诉我…", "Describe the goal and any modules you have…"),
      tune: tr("先打开原版，或描述现有电路和想改的地方…", "Open a version or describe the board and your edit…"),
      pro: tr("输入关键器件、接口速率、电源及板框约束，层数可选…", "Enter components, data rates, power and outline. Layer count is optional…"),
      super: tr("一句话描述目标和必须满足的条件…", "Describe your goal and any hard constraints…"),
    }[workMode];
  if (workMode === "tune" && !awaitingDetail() && (draft?.study || draft?.architecture || draft?.state === "confirm" || current()))
    words.placeholder = tr("说说要改哪里，哪些地方保持不变…", "What should change, and what should stay the same?");
  syncPermit();
  const saved = $(".impact[data-mode=saved]");
  if (saved) saved.hidden = !!draft;
  if (!draft && saved && !comparison) comparing("saved");
  if (turns.length) log.scrollTop = log.scrollHeight;
  else log.scrollTop = 0;
}
function plan() {
  const p = draft.proposal;
  const option = (k, label) =>
    `<label><input id="${k}" type="checkbox" ${p.features[k] ? "checked" : ""}/>${label}</label>`;
  $("#next").innerHTML =
    `<section id="plan"><strong>${base ? "改动预览" : "新工程预览"}</strong><div class="delta">${delta(draft.changes)}</div>
 <div class="options">${option("light", "测量光照")}${option("serial", "调试串口")}</div>
 <div id="summary">${draft.impact ? impactSummary(draft.impact, false) : `<p>${p.board_mm.join(" × ")} mm · ${p.layers} 层 · ${p.parts} 件主板元件</p>`}
 <p>外接：${p.modules.map(esc).join("、")}<br/>另备：${p.extras.map(esc).join("、")}</p></div>
 <p class="caution">USB-C 只供电。未查价，不含固件，暂不能下单。</p>
 ${env.eda ? "" : btn("settings", "未找到 EDA · 查看设置", "link", "tools")}
 <div class="actions"><button class="primary" id="start"></button>${btn("edit", "修改需求")}</div></section>`;
  for (const e of $all(".options input")) e.onchange = updateOptions;
  updateOptions();
}
async function reviseStation() {
  if (busy || !draft?.ticket || words.value.trim()) return;
  const ticket = draft.ticket;
  const options = { light: $("#light").checked, serial: $("#serial").checked };
  lock(true);
  try {
    const revised = await call("revise_station", {ticket, options});
    if (draft?.ticket !== ticket) return;
    draft = {...revised, text: draft.text};
    turns.push({reply: "<p>已按勾选项更新预览，保留原始需求。</p>"});
    renderChat();
  } catch (e) { notice(e.message); }
  finally { lock(false); }
}
function updateOptions() {
  const changed = ["light", "serial"].some(
    (k) => $("#" + k).checked !== draft.proposal.features[k],
  );
  const start = $("#start");
  start.textContent = changed
    ? "重新预览"
    : base
      ? "确认生成新版本"
      : "确认生成新工程";
  start.dataset.act = changed ? "replan" : "start";
  start.disabled = busy || (!changed && !env.eda);
  $("#summary").hidden = changed;
  $(".delta").hidden = changed;
  const mode = changed || !draft.impact ? null : "proposed";
  if (mode !== comparison) comparing(mode);
}
function dismiss() {
  if (!draft) return;
  if (draft.state === "concept" && draft.id)
    sessionStorage.setItem("version", "new");
  draft = null;
  comparing(null);
  $("#next").replaceChildren();
  syncPermit();
  const saved = $(".impact[data-mode=saved]");
  if (saved) saved.hidden = true;
  if (!base) {
    renderFrame();
    showCanvas();
  }
}
// Only answer a complete component query. A mixed requirement must still pass
// through the station parser in full: never drop a requested edit or constraint.
function explainPart(ref, text) {
  const part = viewed.board.parts.find((x) => x.ref === ref);
  if (draft?.state === "confirm" || draft?.question?.choices?.length) {
    notice("请先完成当前方案或追问，再查看元件说明。");
    return;
  }
  if (!part) {
    notice("当前主板上没有这个位号，请查看物料表。");
    return;
  }
  const m = viewed.materials.find((x) => x.refs.includes(ref));
  const roles = {
    U1: "主控芯片，负责运行程序、读取传感器并驱动显示屏。本工程还不含固件。",
    U2: "稳压芯片，为主板提供 3.3 V 电源。",
    J1: "USB-C 供电接口，不能传输数据。",
    J2: "主控调试接口，用于烧录和调试固件。",
    J3: "I²C 扩展接口，用于连接显示屏和传感器。",
    J4: "调试串口，接电脑还需要串口转换器。",
    K1: "复位按键，用于让主控重新启动。",
  };
  const role =
    moduleRole(ref, viewed) ||
    roles[ref] ||
    (ref.startsWith("C")
      ? "电容，规格为 " + m.value + "。"
      : "电阻，阻值为 " + m.value + "。");
  showAgent();
  switchView("map");
  zoom(0);
  pickPart(ref);
  const reply = `<p><b>${esc(ref)}</b> 是${esc(role)}</p><div class="lookup"><strong>${esc(m.model)}</strong><small>${esc(m.code)} · ${part.pins.length} 个焊盘</small><details><summary>${part.nets.length} 个相连网络</summary>${part.nets.map(esc).join("、")}</details>${btn("part", "定位 " + esc(ref), "link", ref)} · ${btn("tab", "主板物料表", "link", "bom")}</div><small>本地查询 · 当前主板回读与物料表</small>`;
  turns.push({ text, reply });
  renderChat();
}
function locally(action) {
  modal.close();
  if (!current()) return;
  if (action === "find") {
    const ref = words.value
      .trim()
      .toUpperCase()
      .replace(/^\/定位\s*/, "");
    if (!viewed.board.parts.some((p) => p.ref === ref)) {
      notice("输入位号，例如 /定位 U1。可在物料表查看全部位号。");
      return;
    }
    switchView("map");
    zoom(0);
    pickPart(ref);
  } else switchView(action);
  if (words.value.trim().startsWith("/")) words.value = "";
  document.body.classList.remove("focus");
}
function tools() {
  dialog(
    "本地指令",
    `${btn("inspectPcb", `${ic("chip")}首板核对<span class="spacer"></span>当前工程 / 导入 PCB`, "command")}<p class="sub">只在当前工程中查看，不调用模型，不会写入工程。也可以在输入框里直接输入指令。</p>${Object.entries(
      commands,
    )
      .map(([cmd, k]) =>
        btn(
          "tool",
          `${ic(views[k]?.[0] || "chip")}${views[k]?.[1] || "定位元件"}<span class="spacer"></span><code>${cmd}${k === "find" ? " U1" : ""}</code>`,
          "command",
          k,
        ),
      )
      .join("")}`,
  );
}
const commands = {
  "/布局": "map",
  "/原理图": "schematic",
  "/物料": "bom",
  "/检查": "checks",
  "/定位": "find",
};
async function preview(answer = null, replies = null, recheck = false, retryBrief = false) {
  let text =
    answer || replies || recheck || retryBrief
      ? draft.text
      : words.value.replace(/[\r\n]+/g, " ").trim();
  if (!text) {
    focusInput();
    return notice("请先输入你的需求。");
  }
  // Whole-turn commands advance the reviewed draft; mixed messages are specifications.
  if (!answer && !replies && !recheck && isExecution(text)) {
    words.value = "";
    return advanceDraft(text);
  }
  if (current() && !answer && !replies && !recheck) {
    const query = text.match(
      /^([a-z]+[0-9]+)\s*是(?:什么|做什么的|干什么的)[？?。]?$/i,
    );
    if (query) {
      words.value = "";
      return explainPart(query[1].toUpperCase(), text);
    }
  }
  if (!replies && !recheck && text.startsWith("/")) {
    if (!current()) return notice("打开已核对的工程才能使用本地指令。");
    const cmd = text.split(/\s+/)[0];
    if (!Object.hasOwn(commands, cmd) || (cmd !== "/定位" && text !== cmd))
      return tools();
    return locally(commands[cmd]);
  }
  // Read-only project commands above do not need a model. Never queue a design
  // for automatic submission when the user returns from Settings.
  if (workMode === "tune" && draft?.study && !answer && !replies && !recheck)
    return adjustStudy(text);
  if (!selected) return settings(true);
  if (workMode === "tune" && viewed?.can_resume && !(await resumeIdea(true))) return;
  const detail = !answer && awaitingDetail();
  const thread = !answer && draft?.architecture ? draft : detail ? draft.layerSource : null;
  const turn = { text: answer ? (answer === "yes" ? "需要" : "不需要") : text };
  const productSource = draft?.product ? (draft.ticket || draft.id) : draft?.layerProduct;
  if (!answer && draft?.kind === "product") {
    text = draft.text + "；补充：" + text;
  }
  if (thread || detail) {
    if (retryBrief || recheck) turn.text = "";
    else if (!replies) text = draft.text + "；补充：" + text;
  }
  if (!thread && !answer && !detail && !productSource) dismiss();
  comparing(null);
  showAgent();
  lock(true);
  const run =
    workMode === "super"
      ? beginPilot(!productSource && !thread && !detail && !answer && !replies && !recheck && !base)
      : null;
  let dispatch = false;
  const started = Date.now();
  const updateWait = () => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    if (run) return pilotWait(run, seconds);
    $("#next").textContent =
      `${names[selected]} · 正在分析方案，已等待 ${seconds} 秒。${seconds >= 15 ? "仍在等待回复，请勿重复提交。" : "未写入工程。"}`;
  };
  updateWait();
  const countdown = setInterval(updateWait, 1000);
  $("#log").scrollTop = $("#log").scrollHeight;
  try {
    const result = await call("preview", {
      work_mode: modeId,
      ...(run ? { task: run.task, auto_draw: run.auto_draw } : {}),
      expected_version: current() ? viewed.version : null,
      text,
      base,
      answer,
      provider: selected,
      ...(productSource ? {product_source:productSource} : {}),
      continuation: thread?.save_key || thread?.id || null,
      replies,
      recheck,
    });
    if (run?.stopped) throw Error("已停止，未提交绘图。");
    const previousDraft = result.continued_intake
      ? thread
      : result.intake && detail ? draft?.prior : null;
    draft = result;
    if (result.question?.id === "copper_layers") {
      draft.layerSource = thread;
      draft.layerProduct = productSource;
    }
    if (workMode === "tune" && thread && draft.architecture)
      draft.originalPlan = thread.architecture.plan;
    if (previousDraft) draft.prior = previousDraft;
    if (replies) {
      text = draft.text;
      turn.text = text.slice(thread.text.length + "；补充：".length);
    }
    draft.text = text;
    if (thread?.id || productSource) sessionStorage.setItem("version", "new");
    if (
      !thread?.alignment?.blocked &&
      questionSlots(thread).length &&
      turns.length
    ) {
      const prior = turns.findLast(
        (t) => t.text === thread.text || t.outlineText === thread.text,
      );
      if (prior)
        prior.reply +=
          "<details><summary>上一轮问题</summary><ol>" +
          serialList(openQuestions(thread)) +
          "</ol></details>";
    }
    if (draft.architecture) turn.outlineText = text;
    turns.push(turn);
    turn.reply = `<p>${esc(deliveryMessage(draft))}</p>`;
    if (
      !recheck &&
      !replies &&
      (["confirm", "concept"].includes(draft.state) ||
        draft.question?.choices?.length ||
        awaitingDetail())
    )
      words.value = "";
    else if (!replies && !recheck) words.value = text;
    dispatch = run?.auto_draw && result.auto_draw && !run.stopped;
  } catch (e) {
    // Persist the sanitized diagnosis only; never echo rejected text or provider payloads.
    if (run?.stopped)
      turns.push({
        reply: "<p>任务已停止，未提交绘图。已发送的请求仍可能计费。</p>",
      });
    else
      turns.push({
        canSaveNote: !base && !thread && !answer && !detail,
        partial: e.partial,
        reply: `<p class="caution preview-error" role="status">已保留输入，本次没有提交绘图。</p><details><summary>查看核对状态</summary><p>${esc(e.message)}</p></details>`,
      });
  } finally {
    clearInterval(countdown);
  }
  // Never dispatch a write from a failure/cleanup path. Once submitted, the
  // job view owns status, including any uncertain native-save outcome.
  if (dispatch && (await autoStart(run))) return;
  pilotRun = null;
  if (!base) {
    renderFrame();
    showCanvas();
  }
  renderChat();
  lock(false);
  if (draft?.layer_proposal) showStudy(draft.layer_proposal, draft.save_key, false);
}
function fill(text) {
  dismiss();
  words.value = text;
  focusInput();
}
function resetChat() {
  $("#autoDraw").checked = false;
  dismiss();
  turns = [];
  comparing(viewed?.impact ? "saved" : null);
  words.value = "";
  renderChat();
  focusInput();
}
function showStatus(job) {
  if (job.live) return updateDrawing(job.live, job);
  const steps = [
    ["validate", "核对方案"],
    ...(job.id.startsWith("product-") ? [["lookup","嘉立创查库"],["design","绘制原理图与 PCB"],["route","原生布线"],["verify","独立重开核对"],["audit","复核工程与生成选项"],["export","制造预审"]] : job.id.startsWith("study-") ? [
        ["design", job.keep_routing ? "核对新板厚与原版布线" : job.keep_routing === false ? "复用原理图并重新布局" : "绘制原理图和 PCB 布局"],
        ...(job.keep_routing ? [] : [["route", "写入走线"]]),
        ["verify", "重开工程并核对图纸"],
        ...(job.outputs?.case ? [["case", "生成外壳设计"]] : []),
        ...(job.outputs?.case_check ? [["case_check", "FreeCAD 装配检查"]] : []),
        ...(job.outputs?.firmware ? [["firmware", "生成固件源码"]] : []),
        ...(job.outputs?.compile ? [["compile", "编译固件"]] : []),
        ...(job.pcb_files ? [["export", "核对 PCB 资料并打包"]] : []),
      ] : job.id.startsWith("fab-")
      ? [
          ["design", "导出制板和装配文件"],
          ["audit", "独立回读与复算"],
        ]
      : job.id.startsWith("route-")
      ? [
          ["design", "写入走线与地铜"],
          ["audit", "重开核对铜连接"],
        ]
      : job.id.startsWith("layout-")
        ? [
            ["design", "写入板框与布局"],
            ["audit", "独立重开核对"],
          ]
        : job.id.startsWith("pads-")
          ? [
              ["design", "导入 PCB 副本"],
              ["audit", "重开并核对焊盘"],
            ]
          : [["design", "绘制与重开"]]),
    ...(job.id.startsWith("station-") ? [["assembly", "核对装配"]] : []),
  ];
  const n = steps.findIndex(([k]) => k === job.stage);
  const elapsed = Number.isInteger(job.elapsed_seconds)
    ? tr(`已用时 ${Math.floor(job.elapsed_seconds / 60)} 分 ${job.elapsed_seconds % 60} 秒`,
         `Elapsed ${Math.floor(job.elapsed_seconds / 60)} min ${job.elapsed_seconds % 60} s`) : "";
  const written = Number.isInteger(job.written_sheets) && job.expected_sheets
    ? tr(`已看到 ${job.written_sheets} / ${job.expected_sheets} 个图页文件，等待重开核对`,
         `${job.written_sheets} / ${job.expected_sheets} sheet files found, awaiting verification`) : "";
  const parts = Number.isInteger(job.written_parts) && job.expected_parts
    ? tr(`已读到 ${job.written_parts} / ${job.expected_parts} 个器件位号`,
         `${job.written_parts} / ${job.expected_parts} designators found`) : "";
  const waiting = job.stage === "design" && Number.isInteger(job.expected_pads)
    && (job.keep_routing === false || (job.expected_sheets && job.written_sheets === job.expected_sheets
        && (!job.expected_parts || job.written_parts === job.expected_parts)));
  const transfer = waiting ? tr(
    `部分工程导入 PCB 需要约 5 分钟。等待嘉立创 EDA 返回后，将自动核对 ${job.expected_pads} 个焊盘并重开工程。`,
    `Some imports take about 5 minutes. After LCEDA responds, we'll verify all ${job.expected_pads} pads and reopen the project automatically.`
  ) : "";
  const detail = [elapsed, written, parts].filter(Boolean).join(" · ");
  $("#next").innerHTML =
    `<div id="status"><h3>正在生成独立版本</h3><ol>${steps.map(([k, t], i) => `<li class="${i === n ? "now" : i < n ? "done" : ""}">${t}</li>`).join("")}</ol><p>${esc(job.message)}</p>${detail ? `<p class="job-progress">${esc(detail)}</p>` : ""}${transfer ? `<p class="job-transfer">${esc(transfer)}</p>` : ""}<small>关闭窗口不会取消保存。请勿重复生成。</small></div>`;
  $("#log").scrollTop = $("#log").scrollHeight;
}
async function watch(job) {
  building = true;
  draft = null;
  showAgent();
  lock(true);
  $("#compose").hidden = true;
  $("#directory").disabled = true;
  beginDrawing(job);
  sessionStorage.setItem("version", job.id);
  if (!base && !job.live)
    $("#canvas").innerHTML =
      '<div class="blank">' +
      ic("board") +
      (job.id.startsWith("product-") ? `<h3>正在生成工程</h3><p>${esc(outputSummary(job.outputs || {}))}</p></div>` : job.id.startsWith("interface-")
        ? "<h3>正在生成信号缓冲子板</h3><p>只画逻辑接口，不包含供电转换或负载驱动。</p></div>"
        : job.id.startsWith("fab-")
        ? "<h3>正在核对制造文件</h3><p>只导出到本地副本，不上传、不下单。</p></div>"
        : job.id.startsWith("route-")
        ? "<h3>正在生成布线副本</h3><p>在独立工程中连接焊盘，原布局不变。</p></div>"
        : job.id.startsWith("layout-")
          ? "<h3>正在生成布局副本</h3><p>未改动原版，不布线或下单。</p></div>"
          : job.id.startsWith("pads-")
            ? "<h3>正在核对 PCB 焊盘</h3><p>只处理本次新副本，不布局或布线。</p></div>"
            : job.id.startsWith("sheet-")
              ? "<h3>正在绘制局部原理图</h3><p>保存后会独立重开工程、逐脚核对网表，不生成 PCB。</p></div>"
              : "<h3>正在生成电路板</h3><p>核对通过后，这里会显示本次绘制的图纸。</p></div>");
  try {
    while (job.state === "building") {
      showStatus(job);
      await new Promise((r) => setTimeout(r, job.live ? 340 : 1100));
      job = await call("progress", { name: job.id });
    }
    env = await call("home");
    syncPreferences();
  } catch (e) {
    job = { ...job, state: "interrupted", message: e.message, disconnected: e.disconnected };
  }
  building = false;
  lock(false);
  if (job.disconnected) {
    // Keep the task identifier for a later refresh even if the project list
    // itself could not be read. A new design would discard that association.
    $("#next").innerHTML = `<p role="alert" class="caution">${esc(job.message)} 未重复提交。恢复连接后可从本地版本查看进度。</p>`;
    return;
  }
  if (drawing?.id === job.id) {
    const session = drawing;
    drawing = null;
    $("#liveDesk").hidden = true;
    $("#liveDrawing").disabled = false;
    const unsent = $("#liveWords").value;
    $("#liveWords").value = "";
    await openVersion(job.state === "review" ? job.id : null);
    if (unsent && !words.value) words.value = unsent;
    if (job.state !== "review")
      turns.push({text:job.description,reply:`<p class="caution">${esc(job.message)}</p>`+session.report+
        (job.recovery_folder ? btn("drawingFolder", tr("查看本次工程目录","Show project folder"),"outline",job.id) : "")});
    if (job.live?.accepted.length && job.state==="review")
      turns.push({reply:"<p>已保留经你确认的摆位，并核对重开后的坐标。"+esc(job.live.accepted.join("、"))+"</p>"});
    turns.push(...session.messages);
    renderChat();
    return;
  }
  if (job.id.startsWith('product-') && job.state !== 'review' && job.description) {
    await openVersion(null);
    turns.push({text: job.description, reply: `<p class="caution" role="status">${esc(job.message)}</p>`});
    renderChat();
    return;
  }
  if (job.state === "review" || env.items.some((it) => it.id === job.id))
    return openVersion(job.id);
  await openVersion(null);
  $("#next").innerHTML =
    `<p class="caution">${esc(job.message)} 请先刷新工程列表，核对保存状态。</p>`;
}
async function start(automatic = false) {
  if (
    !draft?.ticket ||
    !!words.value.trim() ||
    (automatic
      ? !draft.auto_draw || workMode !== "super" || base
      : $("#start")?.dataset.act !== "start") ||
    !env.eda
  )
    return;
  lock(true);
  const ticket = draft.ticket;
  draft = null;
  comparing(null);
  $("#next").textContent = "正在提交已确认的方案…";
  let job;
  try {
    job = await call("start", { ticket, automatic });
  } catch (e) {
    $("#next").innerHTML =
      `<p class="caution">${esc(e.message)} 请先检查本地版本，勿重复提交。</p>`;
    lock(false);
    return;
  }
  return watch(job);
}
async function openVersion(id, expected_version = null) {
  $("#autoDraw").checked = false;
  comparing(null);
  document.body.classList.remove("drawer", "focus");
  showAgent();
  if (!base || current()) buffers.set(base, words.value);
  base = id;
  viewed = null;
  tab = "map";
  draft = null;
  turns = [];
  picked = null;
  words.value = buffers.get(base) || "";
  sessionStorage.setItem("version", base || "new");
  if (base) {
    viewed = { state: "loading" };
    renderFrame();
    showCanvas();
    renderChat();
    lock(true);
    try {
      viewed = await call("result", { name: base, expected_version });
      if (viewed.impact) comparing("saved");
    } catch (e) {
      viewed = { state: "failed", message: e.message };
    }
    if (viewed.state === "building") return watch(viewed);
    if (viewed.state === "concept") {
      draft = { ...viewed, text: viewed.description };
      turns = [
        {
          text: draft.text,
          reply: draft.test_only ? '<p role="alert">'+esc(draft.notice)+'</p>' : draft.product ? `<p>${esc(draft.message)}</p>` : draft.study ? '<p>'+esc(draft.study.title)+' 已保存。左侧可以切换 PCB 和原理图。'+(packageEdition(draft.preflight?.package) ? '点「新建编辑副本」可在嘉立创 EDA 中继续编辑，保留原件和检查记录。' : '请先复制整个工程，再编辑副本。')+'</p>' : draft.fabrication
            ? "<p>制板文件、物料和坐标与工程一致。请看左侧待确认项，先核对控制板和安装尺寸。这里没有向板厂提交任何文件。</p>"
            : draft.placement?.routed
            ? `<p>已重开核对 ${draft.placement.nets} 个网络、${draft.placement.pads} 个焊盘，零飞线。还需要制造文件检查和实物验证。</p>`
            : draft.placement
              ? `<p>已在独立副本重开核对板框、${draft.placement.parts} 件器件和 ${draft.placement.holes.length} 个安装孔。还剩 ${draft.placement.ratlines} 条飞线，不能下单。</p>`
              : draft.pad_review
                ? `<p>已核对 ${draft.pad_review.pads} 个焊盘。可以点选封装上的焊盘，沿同一条网络跳到另一颗器件。板框、布局和走线尚未设计。</p>`
                : draft.active_sheet
                  ? "<p>原理图已保存并重开。请核对引脚、供电和外接接口。调整接线会生成新草案，不会修改这份图纸。</p>"
                  : draft.brief
                    ? `<p>${esc(draft.architecture ? deliveryMessage(draft) : "已打开本地设计草案。可补充条件继续，或另起新设计。")}</p>`
                    : "<p>已打开保存的原话。点「编辑需求」可修改后再发送。</p>",
        },
      ];
      base = null;
      viewed = null;
      words.value = "";
    }
  }
  renderFrame();
  showCanvas();
  renderChat();
  lock(false);
  $("[data-act=tools]").hidden = !current();
  if (!base && !draft) focusInput();
  if (current()) $("#projects .chosen")?.scrollIntoView({ block: "nearest" });
}
async function refresh(first = false) {
  lock(true);
  try {
    env = await call("home");
    if (first) loadPreferences(env.settings);
    else syncPreferences();
    if (env.active) {
      turns = [
        {
          text: env.active.description,
          reply: "<p>已恢复任务进度，不会重新提交。</p>",
        },
      ];
      draft = null;
      renderFrame();
      showCanvas();
      renderChat();
      return await watch(env.active);
    }
    if (!first) {
      renderFrame();
      notice("已重新读取本地版本。");
      return;
    }
    const id = sessionStorage.getItem("version");
    const valid = id && env.items.some((item) => item.id === id);
    await openVersion(valid ? id : null);
    if (env.first_run && !env.settings.warning) welcome(true);
  } finally {
    lock(false);
  }
}
const narrow = matchMedia("(max-width: 1100px)");
function panels() {
  $("#shade").hidden = !document.body.classList.contains("drawer");
  $("[data-act=library]").setAttribute(
    "aria-expanded",
    narrow.matches
      ? !$("#shade").hidden
      : !document.body.classList.contains("hide-library"),
  );
}
function action(a, v) {
  if (a === "close") return modal.close();
  if (a === "library") {
    document.body.classList.remove("focus");
    document.body.classList.toggle(narrow.matches ? "drawer" : "hide-library");
    return panels();
  }
  if (a === "expand") {
    document.body.classList.toggle("focus");
    return;
  }
  if (a === "assistant") {
    if (document.body.classList.contains("focus")) showAgent();
    else document.body.classList.toggle("hide-agent");
    return;
  }
  if (a === "marks") {
    marksVisible = !marksVisible;
    drawChanges();
    return;
  }
  if (a === "locateChanges") {
    if (!comparison || !current()) return;
    switchView("map");
    marksVisible = true;
    zoom(0);
    pickPart(null);
    drawChanges();
    return;
  }
  if (a === "zoom") return zoom?.(Number(v));
  if (a === "tab") return switchView(v);
  if (a === "part") {
    switchView("map");
    zoom(0);
    pickPart(v);
    return;
  }
  if (a === "unpick") return pickPart(null);
  if (a === "stopPilot") return stopPilot();
  if (busy || !env) return;
  if (!allowed("parts") && ["designWords", "designOutline", "inputStudy", "lookupParts", "checkIO", "partDialog", "measureDialog", "prepareSystem"].includes(a)) return permissionSettings("parts");
  if (!allowed("draw") && ["start", "inputStudy", "prepareStudy", "prepareSystem", "modelStudy", "prepareLayout", "prepareRoute", "prepareFab", "prepareInterface", "prepareSheet", "preparePads"].includes(a)) return permissionSettings("draw");
  switch (a) {
    case "origin":
      if (viewed?.origin)
        return openVersion(viewed.origin.id, viewed.origin.version);
      return;
    case "explain":
      return explainPart(v, v + " 是什么？");
    case "tool":
      if (v === "find") {
        modal.close();
        fill("/定位 ");
        return;
      }
      return locally(v);
    case "inspectPcb":
      return inspectPcb();
    case "receivePcb":
      return receivePcb();
    case "tools":
      return tools();
    case "settings":
      return settings(false, v || "models");
    case "compose":
      return focusInput();
    case "targetLayers":
      if (workMode !== "pro" || draft || base || !["auto", "2", "4", "6", "8"].includes(v)) return;
      words.value = (v === "auto" ? "" : v + " 层 PCB，") + words.value.replace(/^[2468] 层 PCB，/, "");
      return focusInput();
    case "tuneExample":
      if (workMode !== "tune" || !(draft?.study || (current() && !draft))) return;
      if (!words.value.trim()) words.value = v;
      return focusInput();
    case "recheck":
      if (busy || !draft?.alignment?.blocked) return;
      return preview(null, null, true);
    case "correct":
      if (!draft?.architecture) return;
      words.placeholder = "哪里理解错了？直接说你要怎样用它…";
      if (!selected) return settings();
      return focusInput();
    case "guide":
      return openGuide();
    case "candidate":
      return fill(draft.candidate);
    case "detach":
      dismiss();
      renderChat();
      return focusInput();
    case "refine":
      if (draft?.architecture) return !selected ? settings() : focusInput();
      return fill(draft.text);
    case "recoverInterface": {
      const partial = turns.at(-1)?.partial;
      if (draft || base || !partial || !canBuildInterface(partial)) return;
      if (partial.description !== words.value.replace(/[\r\n]+/g, " ").trim())
        return notice("原话已经改动，请重新发送后再预览。");
      draft = { ...partial, text: partial.description };
      words.value = "";
      turns.push({ text: draft.text, reply: `<p>${esc(deliveryMessage(draft))}</p>` });
      renderFrame();
      showCanvas();
      renderChat();
      return prepareInterface();
    }
    case "retryBrief":
      if (busy || base || !draft?.intake || !draft.prior) return;
      if (words.value.trim()) return notice("输入框还有未发送的内容，请先发送或清空。");
      return preview(null, null, false, true);
    case "restorePrior": {
      if (busy || base || !draft?.intake || !draft.prior) return;
      if (words.value.trim()) return notice("请先处理输入框内尚未发送的内容。");
      const last = draft;
      draft = last.prior;
      turns.push({ reply: "<p>已返回上版方案。新补充未用于这版的查库和接线。</p>" +
        btn("restoreIntake", "回看含补充的底稿", "link", String(turns.length)), intakeCopy: last });
      renderFrame(); showCanvas(); renderChat();
      return;
    }
    case "restoreIntake": {
      const last = turns[Number(v)]?.intakeCopy;
      if (!last || busy || base || !draft || draft !== last.prior) return;
      draft = last;
      renderFrame(); showCanvas(); renderChat();
      return;
    }
    case "saveNote":
      if (draft?.intake && !base) {
        if (words.value.trim()) return notice("请先发送或清空输入框里的补充，再保存。");
        return saveIdea(true);
      }
      if (!draft && !base && turns.at(-1)?.canSaveNote) return saveIdea(true);
      return;
    case "saveBrief":
      return saveIdea();
    case "independent": {
      const t = draft.text;
      return openVersion(null).then(() => fill(t));
    }
    case "apply":
      return applyPrefs();
    case "modes":
      return showModes();
    case "chooseMode":
      return applyPrefs(v);
    case "editModel":
      return editModel(v);
    case "removeModel":
      return removeModel();
    case "backModels":
      return backModels();
    case "probe":
      return probe();
    case "externalStep":
      return externalStep();
    case "boardStep":
      return boardStep();
    case "exportStep":
      return exportStep();
    case "checkIO":
      return checkIO();
    case "peerDialog":
      return peerDialog();
    case "measureDialog":
      return measureDialog();
    case "partDialog":
      return partDialog(v);
    case "boardCheck":
      return boardCheck(v);
    case "prepareFab":
      return prepareFab();
    case "prepareRoute":
      return prepareRoute();
    case "prepareLayout":
      return prepareLayout(v);
    case "boardStudy":
      return boardStudy(v);
    case "preparePads":
      return preparePads();
    case "resumeIdea":
      return resumeIdea();
    case 'designWords':
      return designFromWords();
    case 'designOutline':
      return designFromOutline();
    case 'prepareSystem':
      return prepareSystem();
    case 'reviewSystem':
      if (!allowed("draw")) return permissionSettings("draw");
      return reviewSystem();
    case 'recoverCase':
      if (!allowed("draw")) return permissionSettings("draw");
      return recoverCase();
    case 'copyPcbProject':
      return copyPcbProject();
    case 'pcbPackage':
      if (!busy && draft?.preflight?.package?.status === "verified")
        return call("preflight_folder", {name:draft.id, expected_version:draft.version, package:true});
      return;
    case 'pcbExplorer':
      return openPinExplorer();
    case 'studyDetails': {
      const section = $("#manufacturingReview");
      if (section) {
        section.tabIndex = -1;
        section.focus({preventScroll:true});
        section.scrollIntoView({block:"start"});
      }
      return;
    }
    case 'revisePcb':
      if (!allowed("draw")) return permissionSettings("draw");
      return revisePcb();
    case 'comparePcb':
      return comparePcb();
    case 'rebuildPcb':
      if (!allowed("draw")) return permissionSettings("draw");
      return rebuildPcb();
    case 'preflightFolder':
      if (draft?.preflight?.status === "review")
        return call("preflight_folder", {name:draft.id, expected_version:draft.version});
      return;
    case 'findPlacement':
      if (!busy && draft?.preflight?.status === "review" && draft.preflight.placements)
        showPlacement(draft.preflight);
      return;
    case 'inputStudy':
      return prepareStudy(false, true);
    case 'modelStudy':
      return prepareStudy(true);
    case 'prepareStudy':
      return prepareStudy();
    case 'studyPage': {
      if (!draft?.pages) return;
      const image = $('#studyPreview');
      image.src = [draft.layout,...draft.pages][Number(v)] || draft.layout;
      for (const page of $all(".native-view [data-act=studyPage]"))
        page.setAttribute("aria-pressed",page.dataset.value === v);
      image.alt = Number(v) ? "原理图 · 第 "+Number(v)+" 页" : "嘉立创 EDA 中的 PCB";
      zoom?.reset?.();
      return;
    }
    case "prepareInterface":
      return prepareInterface();
    case "prepareSheet":
      return prepareSheet();
    case "sheetFolder":
      if (draft?.active_sheet) return call("folder", { name: draft.id });
      return;
    case "sheetZoom":
      return sheetZoom();
    case "wireDialog":
      return wireDialog(v);
    case "lookupParts":
      return lookupParts(v);
    case "preview":
      return preview();
    case "pickDetail": {
      const options = draft?.focus?.options || (awaitingDetail() && draft.question.options);
      if (options?.[v]) {
        if (words.value.trim() && !options.includes(words.value))
          return notice("输入框里有你的补充，已保留。请先发送或清空再选。");
        words.value = options[v];
        return focusInput();
      }
      return;
    }
    case "downloadBrief":
      return downloadBrief();
    case "answer":
      return preview(v);
    case "edit":
      return fill(draft.text);
    case "fill":
      return fill(v);
    case "replan":
      return reviseStation();
    case "start":
      return start();
    case "reset":
      return resetChat();
    case "open":
      return openVersion(v);
    case "new":
      return openVersion(null).then(() => {
        buffers.delete(null);
        words.value = "";
      });
    case "refresh":
      return refresh();
    case "drawingFolder":
      return call("folder", { name:v });
    case "folder":
      if (draft?.study || draft?.product && draft.id) return call("folder", {name:draft.id});
      if (base) return call("folder", { name: base });
  }
}
$("#autoDraw").onchange = syncPermit;
words.oninput = () => {
  // A command often arrives over several keystrokes or IME composition events.
  // Hide the old authorization while typing; only a submitted edit retires it.
  if (draft?.state === "confirm") {
    if (!words.value.trim()) return renderChat();
    comparing(null);
    $("#next").replaceChildren();
    return;
  }
  if (workMode === "tune" && draft?.study) return;
  if (draft?.kind !== "product" && !draft?.architecture && !awaitingDetail()) dismiss();
};
words.onkeydown = (e) => {
  const ctrl = env?.settings.options.general.send === "ctrl";
  if (e.key === "Enter" && !e.isComposing && !e.shiftKey && !e.altKey && !e.metaKey && e.ctrlKey === ctrl) {
    e.preventDefault();
    if (!busy) $("[data-act=preview]").click();
  }
};
document.addEventListener("click", async (e) => {
  const button = e.target.closest("button[data-act]");
  if (!button) return;
  try {
    await action(button.dataset.act, button.dataset.value);
  } catch (err) {
    notice(err.message);
  } finally {
    panels();
  }
});
document.addEventListener("keydown", (e) => {
  if (modal.open || e.key !== "Escape") return;
  if (document.body.classList.contains("drawer")) {
    document.body.classList.remove("drawer");
    panels();
  } else if (document.body.classList.contains("focus"))
    document.body.classList.remove("focus");
  else if (picked && tab === "map") pickPart(null);
  else document.body.classList.remove("focus", "hide-agent");
});
initLiveDesk();
narrow.onchange = () => {
  document.body.classList.remove("drawer", "hide-library");
  panels();
};
panels();
refresh(true).catch((e) => notice(e.message));
setInterval(() => {
  if (env) call("ping").catch(() => notice("工作台已断开连接，请重新打开。"));
}, 60000);

window.addEventListener("pywebviewready", () => {
  const frame = window.pywebview.api.frame;
  if (!frame) return;
  if (document.body.classList.contains("chat-only")) frame("compact");
  const controls = $("#window-controls");
  const toggle = $('[data-window="toggle"]');
  controls.hidden = false;
  controls.onclick = (event) => {
    const button = event.target.closest("button");
    if (button) frame(button.dataset.window);
  };
  $(".topbar").onmousedown = (event) => {
    if (event.button !== 0 || event.target.closest("button")) return;
    event.preventDefault();
    const move = (next) => {
      if (!(next.buttons & 1)) return stop();
      if (Math.hypot(next.screenX - event.screenX, next.screenY - event.screenY) < 4) return;
      stop();
      frame("drag");
    };
    const stop = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", stop);
      window.removeEventListener("blur", stop);
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", stop);
    window.addEventListener("blur", stop);
  };
  $(".topbar").ondblclick = (event) => {
    if (!document.body.classList.contains("chat-only") && !event.target.closest("button")) frame("toggle");
  };
  async function syncFrame() {
    const full = await frame("state");
    document.body.classList.toggle("window-maximized", full);
    toggle.title = full ? "还原" : "最大化";
    toggle.setAttribute("aria-label", toggle.title);
    toggle.querySelector("path").setAttribute("d", full ? "M4 8h12v12H4z M8 8V4h12v12h-4" : "M5 5h14v14H5z");
  }
  window.addEventListener("resize", syncFrame);
  syncFrame();
  ["w", "e", "n", "nw", "ne", "s", "sw", "se"].forEach((edge, i) => {
    const grip = document.createElement("div");
    grip.className = `resize-edge edge-${edge}`;
    grip.onmousedown = (event) => {
      if (event.button === 0) frame(i + 1);
    };
    document.body.append(grip);
  });
});
