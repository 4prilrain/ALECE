"use strict";

// A proposal is read-only. A separate one-use ticket authorizes a copy, never the source.
async function preparePads() {
  if (busy || !draft?.active_sheet || draft.pad_review || !draft.id) return;
  const source = draft.id;
  lock(true);
  try {
    const plan = await call("prepare_pads", { source });
    if (draft?.id !== source) return;
    dialog(
      "核对原理图与 PCB 焊盘",
      `<div class="part-form"><p>在新副本中导入 ${plan.parts} 件器件、${plan.footprints} 种封装，预计核对 ${plan.pads} 个焊盘（含 ${plan.nc} 个留空）。原工程不动。</p>
      <p>先看还缺什么：</p>${padConditions(plan.conditions)}
      <p>确认后将启动嘉立创 EDA，在副本中导入、保存并独立重开。不会规划板框、布局、布线或下单。</p>
      <button type="button" id="importPads" class="primary">确认导入副本并核对</button> ${btn("close", "取消", "outline")}</div>`,
      "pad-confirm",
    );
    $("#importPads").onclick = async () => {
      if (busy || draft?.id !== source || draft.pad_review) return;
      modal.close();
      lock(true);
      try {
        await watch(await call("start", { ticket: plan.ticket }));
      } catch (e) {
        notice(e.message + " 请先核对本地版本，勿重复提交。");
      } finally {
        lock(false);
      }
    };
  } catch (e) {
    notice(e.message);
  } finally {
    lock(false);
  }
}

function padConditions(tasks) {
  const states = {
    connected: "已连接",
    missing: "待接入",
    external: "需外接",
    unverified: "未验证",
  };
  return `<div class="pad-tasks">${tasks
    .map((t) => {
      const text = `<b>${esc(t.kind)}</b> <span class="task-${esc(t.status)}">${states[t.status]}</span>`;
      const detail = `<p>${esc(t.text)}</p>`;
      if (!t.ports.length) return `<div>${text}${detail}</div>`;
      return `<details><summary>${text} · ${t.ports.length} 个网络</summary>${t.ports.map(([net, pins]) => `<code>${esc(net)} → ${pins.map(esc).join("、")}</code>`).join("")}</details>${detail}`;
    })
    .join("")}</div>`;
}

function padReview(r, plans) {
  if (!r) return "";
  return `<section class="pad-review"><h3>PCB 焊盘与原理图一致</h3>
  <div class="link-counts"><span><b>${r.parts}</b> 件器件</span><span><b>${r.footprints}</b> 种封装</span><span><b>${r.pads}</b> 个焊盘</span><span><b>${r.nets}</b> 个网络</span></div>
  <p>${r.smd} 个贴片焊盘，${r.pth} 个金属化通孔焊盘；其中 ${r.nc} 个按原理图留空。</p>
  <div class="pad-lens"><div class="pad-select">
  <label>查看器件<select id="padPart">${r.items.map((c) => `<option value="${esc(c.ref)}">${esc(c.ref)} · ${esc(c.mpn)}</option>`).join("")}</select></label>
  <label>引脚 / 网络<select id="padNumber"></select></label></div>
  <div class="pad-frame"><div class="pad-caption"><span>TOP &nbsp;/&nbsp; 封装顶视</span><span class="pad-key">橙色选中 · 灰色留空</span><span id="padPackage"></span></div><div id="padDrawing"></div></div>
  <div id="padReadout" aria-live="polite"></div></div>
  <p class="pad-scope"><b>尚未布局布线</b> · ${r.ratlines} 条飞线表示仍需布线的连接。上图按重开后读取的焊盘绘制，不是整板布局。</p>
  ${plans ? studyList(plans) : ""}
  ${btn("sheetFolder", "打开 PCB 副本目录", plans ? "outline" : "primary")}
  <h3>布局前还缺什么？</h3>${padConditions(r.conditions)}</section>`;
}

// Use actual local pad centres, dimensions, rotation and drill diameter, in LCEDA mil.
function padDrawing(part, selected) {
  const pads = part.pads;
  const bounds = (axis) => pads.reduce(
    (edge, p) => Math.max(edge, Math.abs(p[axis]) + Math.max(p.shape[1], p.shape[2]) / 2),
    0,
  );
  const w = bounds("x") * 1.12,
    h = bounds("y") * 1.12;
  const nodes = pads
    .map((p) => {
      const [shape, width, height] = p.shape;
      const current = selected.number === p.number;
      const cls = current
        ? "selected"
        : p.net && p.net === selected.net
          ? "linked"
          : !p.net
            ? "nc"
            : "";
      return `<g class="${cls}" data-pad="${esc(p.number)}" transform="translate(${p.x} ${-p.y}) rotate(${-p.rotation})"><title>${esc(part.ref)}.${esc(p.number)} · ${esc(p.net || "留空")}</title>
    <rect x="${-width / 2}" y="${-height / 2}" width="${width}" height="${height}" rx="${shape === "RECT" ? 0 : Math.min(width, height) / 2}"/>${p.hole ? `<circle r="${p.hole / 2}"/>` : ""}</g>`;
    })
    .join("");
  // Check the complete selection label against each rotated pad. The same
  // selection remains available via the inspector and the individual titles.
  const text = String(part.ref) + "." + String(selected.number);
  const size = Math.min(w, h) * 0.13;
  const width = Array.from(text).length * size * 0.62;
  const free = width < 2 * w && pads.every((p) => {
    const angle = p.rotation * Math.PI / 180;
    const c = Math.abs(Math.cos(angle)), s = Math.abs(Math.sin(angle));
    const dx = (p.shape[1] * c + p.shape[2] * s) / 2;
    const dy = (p.shape[1] * s + p.shape[2] * c) / 2;
    return Math.abs(p.x) - dx > width / 2 + size / 2 ||
           Math.abs(p.y) - dy > size;
  });
  const label =
    free
      ? `<text x="0" y="0" text-anchor="middle" dominant-baseline="central" fill="#e2f0e5" font-size="${size}" textLength="${width}" lengthAdjust="spacingAndGlyphs" font-family="monospace">${esc(text)}</text>`
      : "";
  return `<svg viewBox="${-w} ${-h} ${2 * w} ${2 * h}" role="img" aria-label="${esc(part.ref)} 封装焊盘，橙色为当前引脚，灰色为留空">${nodes}${label}</svg>`;
}

function mountPads(report, io) {
  const ref = $("#padPart"),
    number = $("#padNumber"),
    preview = $("#padDrawing"),
    readout = $("#padReadout");
  const mm = (v) => (v * 0.0254).toFixed(3);
  let part;
  function paint() {
    const selected = part.pads.find((p) => p.number === number.value);
    if (!selected) return;
    preview.innerHTML = padDrawing(part, selected);
    const peers = [];
    if (selected.net)
      for (const c of report.items)
        for (const p of c.pads) {
          if (p !== selected && p.net === selected.net)
            peers.push(`${c.ref}.${p.number}`);
        }
    const [, width, height] = selected.shape;
    let meaning = "";
    if (io?.assignments) {
      const key = /^KEY(\d+)$/.exec(selected.net);
      if (key) meaning = `${io.assignments[Number(key[1]) - 1]} · 按下为低`;
      if (/^D\d+$/.test(part.ref)) {
        const diode = io.components.find((item) => item.ref === part.ref);
        const polarity = diode?.labels[selected.number];
        if (polarity === "A") meaning = "阳极 A · 接限流电阻";
        if (polarity === "K") meaning = "阴极 K · 接地";
      }
    }
    readout.innerHTML = `<div class="pad-lead"><b>${esc(part.ref)}.${esc(selected.number)}</b><span>→</span><b>${esc(selected.net || "按图留空")}</b></div>
      ${meaning ? `<small>${esc(meaning)}</small>` : ""}
    <small>${selected.hole ? "通孔 · 孔径 " + mm(selected.hole) + " mm" : "贴片"} · ${mm(width)} × ${mm(height)} mm</small>
      ${peers.length ? `<div class="pad-peers">还接到 ${peers.map((endpoint) => btn("jumpPad", esc(endpoint), "", endpoint)).join("")}</div>` : ""}`;
  }
  function choose(pin) {
    part = report.items.find((c) => c.ref === ref.value);
    $("#padPackage").textContent = part.package;
    number.innerHTML = part.pads
      .map(
        (p) =>
          `<option value="${esc(p.number)}">${esc(p.number)} · ${esc(p.net || "留空")}</option>`,
      )
      .join("");
    if (pin) number.value = pin;
    paint();
  }
  ref.onchange = () => choose();
  number.onchange = paint;
  preview.onclick = (e) => {
    const item = e.target.closest("[data-pad]");
    if (item) {
      number.value = item.dataset.pad;
      paint();
    }
  };
  readout.onclick = (e) => {
    const target = e.target.closest('[data-act="jumpPad"]');
    if (!target) return;
    const [component, ...numberParts] = target.dataset.value.split(".");
    ref.value = component;
    choose(numberParts.join("."));
    number.focus({ preventScroll: true });
  };
  choose();
}

function studyList(plans) {
  return `<section class="study-list"><h3>板子拿在手里，怎么用？</h3>
    <p>先看板子大小、按键顺序和接线口的位置。预排只用已核对的器件，不改图纸。</p>
    ${btn("boardStudy", "试排板面", "primary")}
    ${plans.records
      .map((r, i) => {
        const title = `${r.choices.width} × ${r.choices.height} mm · 接口在${r.choices.header === "top" ? "上" : "下"} · ${r.choices.first_key === "right" ? "从右往左" : "从左往右"}`;
        const checks = plans.checks?.records || [];
        return `<div class="check-row">${btn("boardStudy", title, "outline", String(i))}
        ${plans.ids ? btn("boardCheck", "核对电路与安装", "outline", String(i)) : ""}
        ${checks.map((c, n) => (c.plan_id === plans.ids[i] ? btn("boardCheck", `记录 ${n + 1} · ${reviewLabel(c)} · ${mountTitle(c.answers.mechanical.mount)}`, "outline", `${i}:${n}`) : "")).join("")}${checks.map((c, n) => (c.plan_id === plans.ids[i] && c.draft_allowed && plans.review_ids?.[n] ? btn("prepareLayout", `用记录 ${n + 1} 生成布局副本`, "primary", plans.review_ids[n]) : "")).join("")}</div>`;
      })
      .join("")}
    ${plans.checks?.rejected ? `<p role="alert">有 ${plans.checks.rejected} 份核对记录无法复算，已忽略。请检查预排和工程。</p>` : ""}
    ${plans.rejected ? `<p role="alert">有 ${plans.rejected} 份预排与当前工程不一致，已忽略。请重新预排。</p>` : ""}</section>`;
}

function studyMap(r, items, review = null) {
  const { width, height } = r.choices;
  const pads = new Map(items.map((p) => [p.ref, p.pads]));
  const nodes = r.boxes
    .map((b) => {
      const { x, y, rx, ry, ref } = b;
      const dots = pads
        .get(ref)
        .map((p) => {
          const [shape, w, h] = p.shape;
          const cx = p.x * 25.4,
            cy = -p.y * 25.4;
          return `<g transform="translate(${cx} ${cy}) rotate(${-p.rotation})"><rect x="${-w * 12.7}" y="${-h * 12.7}" width="${w * 25.4}" height="${h * 25.4}" rx="${shape === "RECT" ? 0 : Math.min(w, h) * 12.7}" fill="#f5c88c"/><title>${esc(ref)}.${esc(p.number)} · ${esc(p.net)}</title>${p.hole ? `<circle r="${p.hole * 12.7}" fill="#103c3f"/>` : ""}</g>`;
        })
        .join("");
      return `<g transform="translate(${x} ${y})"><rect x="${-rx}" y="${-ry}" width="${2 * rx}" height="${2 * ry}" fill="#115557" stroke="#92c3b7" stroke-width="85" rx="200"/>${dots}<text x="0" y="${ry + 1350}" text-anchor="middle" fill="#fbfaf5" font-size="1250">${esc(ref)}</text></g>`;
    })
    .join("");
  const zones =
    review?.mechanical.zones
      .map((z) => {
        const color = { mount: "#f7c078", finger: "#b2e5de", plug: "#d9c1ff" }[
          z.kind
        ];
        return `<g><title>${esc(z.ref)} · ${esc({ finger: "手指区", plug: "插拔区", mount: "安装区" }[z.kind])}</title><rect x="${z.x - z.rx}" y="${z.y - z.ry}" width="${2 * z.rx}" height="${2 * z.ry}" fill="${color}" fill-opacity="0.09" stroke="${color}" stroke-width="120" stroke-dasharray="380 220"/>${z.kind === "mount" ? `<circle cx="${z.x}" cy="${z.y}" r="${z.drill_um / 2}" fill="#103c3f" stroke="${color}" stroke-width="120"/><text x="${z.x}" y="${z.y + 400}" text-anchor="middle" fill="${color}" font-size="1200">${esc(z.ref)}</text>` : ""}</g>`;
      })
      .join("") || "";
  const order = [...r.actions];
  if (r.choices.first_key === "right") order.reverse();
  const figure = `<div class="folio">TOP　/　板面预排 · ${width} × ${height} mm</div>
  <svg role="img" aria-label="板面预排，顶视图" viewBox="0 0 ${width * 1000} ${height * 1000}"><rect width="100%" height="100%" rx="350" fill="#103c3f"/>${nodes}${zones}</svg>
  <p>从左到右：${order.map((a) => `<b>${esc(a.label)}</b>（${esc(a.ref)} → ${esc(a.pin)}）`).join("、")}。</p>`;
  if (review) return figure;
  return `<div class="study-proof">${figure}
  <p>默认外接 3.3 V 控制板、共地，排针朝上插接。此图是顶视投影，接口在上边或下边不改变引脚顺序。无安装孔。</p>
  <details><summary>器件与间距依据</summary><ul>${r.bom.map((p) => `<li>${esc(p.code)} · ${esc(p.mpn)} × ${p.qty}</li>`).join("")}</ul><p>采用封装图形和焊盘的外接矩形。预排边距和器件间距至少 2 mm，按键中心距至少 16 mm，是试排偏好，不是板厂规则。</p></details>
  <ul class="caution">${serialList(r.pending)}</ul></div>`;
}

function boardStudy(index) {
  if (busy || !draft?.board_plans || !draft.pad_review || !draft.id) return;
  const source = draft.id;
  const prior =
    index !== "" && index != null
      ? draft.board_plans.records[Number(index)]
      : null;
  const initial = prior?.choices || {
    width: 50,
    height: 35,
    header: "top",
    first_key: "left",
  };
  const single = draft.io_trial.keys === 1;
  dialog(
    "试排板面",
    `<form id="studyForm" class="part-form">
    <p>可调整宽高。仅保存选择和预排数据，不调用模型，不改动 EDA 工程。</p>
    <div class="study-fields"><label>宽度（mm）<input name="width" type="number" min="0.001" step="0.001" required value="${initial.width}"></label>
    <label>高度（mm）<input name="height" type="number" min="0.001" step="0.001" required value="${initial.height}"></label>
    <label>接线口位置<select name="header"><option value="top">上边</option><option value="bottom">下边</option></select></label>
    ${single ? "" : `<label>第一个按键 · ${esc(draft.io_trial.assignments[0])}<select name="first_key"><option value="left">在左边</option><option value="right">在右边</option></select></label>`}</div>
    <p role="alert" id="studyError"></p><button type="submit" class="outline" id="previewStudy">预览排布</button>
    <div id="studyResult" aria-live="polite"></div>
    <button type="button" class="primary" id="saveStudy" hidden>确认并保存预排</button></form>`,
  );
  const form = $("#studyForm"),
    out = $("#studyResult"),
    save = $("#saveStudy"),
    error = $("#studyError");
  form.elements.header.value = initial.header;
  if (!single) form.elements.first_key.value = initial.first_key;
  let approval = null,
    serial = 0;
  const clear = () => {
    serial++;
    approval = null;
    out.innerHTML = "";
    error.textContent = "";
    save.hidden = true;
  };
  form.oninput = clear;
  if (prior) out.innerHTML = studyMap(prior, draft.pad_review.items);
  async function send(commit) {
    if (!form.reportValidity() || busy || (commit && !approval)) return;
    const options = {
      width: form.elements.width.valueAsNumber,
      height: form.elements.height.valueAsNumber,
      header: form.elements.header.value,
      first_key: single ? "left" : form.elements.first_key.value,
    };
    const stamp = ++serial;
    error.textContent = "";
    if (!commit) {
      approval = null;
      save.hidden = true;
      out.innerHTML = "";
    }
    lock(true);
    for (const el of form.elements) el.disabled = true;
    try {
      const result = await call("board_study", {
        source,
        options,
        approval: commit ? approval : null,
      });
      if (draft?.id !== source || stamp !== serial) return;
      if (result.saved) {
        if (modal.open && form.isConnected) modal.close();
        await openVersion(source);
        notice("预排已保存，未修改 PCB。可在原副本中重新查看。");
      } else if (form.isConnected && modal.open) {
        out.innerHTML = studyMap(result.study, draft.pad_review.items);
        approval = result.approval;
        save.hidden = false;
        out.scrollIntoView({ block: "nearest" });
      }
    } catch (e) {
      error.textContent = e.message;
      save.hidden = true;
      approval = null;
    } finally {
      for (const el of form.elements) el.disabled = false;
      lock(false);
    }
  }
  form.onsubmit = (e) => {
    e.preventDefault();
    send(false);
  };
  save.onclick = () => send(true);
}

const currentTitles = {
  vio: "按键供电",
  pin: "单个灯脚",
  outputs: "全部灯脚合计",
  total: "控制板总余量",
};
function reviewLabel(review) {
  return { blocked: "有冲突", pending: "待补资料", screened: "初筛通过" }[
    review.state
  ];
}
function mountTitle(mount) {
  return { unknown: "安装待定", loose: "不留孔", pair: "两孔" }[mount];
}
function reviewReport(r, plan, items) {
  const m = r.mechanical,
    e = r.electrical;
  const status = r.draft_allowed
    ? "可以继续研究布局草案"
    : "请先处理安装条件或冲突";
  const ma = (n) => (n == null ? "待补" : `${n / 1000} mA`);
  const meter = Object.entries(currentTitles)
    .map(([k, title]) => {
      const limit = r.answers.budget_ua[k];
      return `<div ${limit != null && limit < e.needed_ua[k] ? 'class="caution"' : ""}><span>${title}</span><b>${ma(e.needed_ua[k])}</b><span>${ma(limit)}</span></div>`;
    })
    .join("");
  return `<div class="study-proof">
    <h3>${reviewLabel(r)} · ${status}</h3>
    ${r.conflicts.length ? `<ul class="caution">${serialList(r.conflicts)}</ul>` : ""}
    ${r.missing.length ? `<ul>${serialList(r.missing)}</ul>` : ""}
    ${studyMap(plan, items, r)}
    <p>虚线是预留范围：浅绿为手指，浅紫为插头。${m.holes.length ? `橙色为建议孔位，直径 ${m.holes[0].drill_um / 1000} mm。自左上角向右、向下：${m.holes.map((h) => `${h.ref} (${h.x / 1000}, ${h.y / 1000}) mm`).join("、")}。` : `当前${mountTitle(r.answers.mechanical.mount)}。`}</p>
    <div class="folio">3.3 V 共地　/　按键全按、灯全亮</div>
    <div class="check-current"><div><span>项目</span><span>筛查需求</span><span>填写的余量</span></div>${meter}</div>
    <p>按键从 VIO 取电，灯由控制板输出脚供电。总余量按共用电源估算，各行不能再相加。${e.match.state === "matched" ? "脚序、方向和电平与填写的资料相符，不代表能直插。" : "尚不能确认可直连。"}</p>
    <details><summary>逐路查看焊盘、阻值和计算假设</summary>
    <ul>${e.paths.map((b) => `<li>J1.${b.pin} · ${esc(b.net)} → ${esc(b.device)}，${esc(b.resistor)} ${b.ohm / 1000} kΩ：标称试算 ${ma(b.nominal_ua)}，留量筛查 ${ma(b.screen_ua)}。</li>`).join("")}</ul>
    <p>依据原理图与 PCB 回读的连接和物料。按 I = U / R，灯压降保守取零；筛查暂按电压上浮 5%、阻值下浮 5%，每路向上取整到 µA。不是器件规格、实测电流或亮度保证。</p>
    <p>仅作顶视试排：按键中心预留 12 mm 方区，可伸出开放板边；排针外扩 2 mm；选孔时每孔预留 7 mm 方区。均是工具假设，不是厂家要求。</p></details>
    <ul class="caution">${serialList(r.unverified)}</ul></div>`;
}

function boardCheck(value) {
  if (busy || !draft?.id || !draft.board_plans?.ids || !draft.pad_review)
    return;
  const [index, n] = value.split(":"),
    source = draft.id,
    plans = draft.board_plans;
  const plan = plans.records[index],
    plan_id = plans.ids[index],
    saved = plans.checks.records[n];
  if (!plan || (saved && saved.plan_id !== plan_id)) return;
  const io = draft.io_trial,
    items = draft.pad_review.items;
  const prev = saved?.answers,
    prior = prev?.mechanical;
  const order = [...plan.actions];
  if (plan.choices.first_key === "right") order.reverse();
  dialog(
    "核对电路与安装",
    `<form id="boardCheckForm" class="part-form">
    <div class="folio">${plan.choices.width} × ${plan.choices.height} mm　/　接口在${plan.choices.header === "top" ? "上" : "下"}边</div>
    <p>从左到右：${order.map((a) => esc(a.label)).join("、")}。请按实际使用方式核对。不确定可留空，记录单独保存，不改 PCB。</p>
    <div class="study-fields">
    <label>尺寸合适吗？<select name="size"><option value="unknown">尚未确认</option><option value="yes">宽高已确认</option></select></label>
    ${order.length > 1 ? `<label>希望「${esc(plan.actions[0].label)}」在<select name="first_key"><option value="unknown">未决定</option><option value="left">左边</option><option value="right">右边</option></select></label>` : ""}
    <label>怎样安装？<select name="mount"><option value="unknown">安装待定</option><option value="loose">开放放置，不留孔</option><option value="pair">左右各留一个孔</option></select></label>
    <label>上方能按键和插拔吗？<select name="access"><option value="unknown">尚未确认</option><option value="open">上方开放</option><option value="obstructed">有遮挡</option></select></label></div>
    <details id="boardPeer" ${prev?.peer ? "open" : ""}><summary>控制板接线与可用电流 · ${io.peer ? "已沿用原图脚位" : "有资料再填"}</summary>
    ${io.peer ? `<p>脚位来自原理图阶段，修改请返回接线方案。</p>${portResult(io.check)}` : `<p>以下只补充本次核对，不覆盖原图。整组留空表示未知。</p>${peerFields({ ...io, peer: prev?.peer })}`}
    <p>按控制板资料填写扣除其他负载后能持续提供的电流（mA），不要填写极限值。多路灯取其中最小的单脚余量。留空不代表零。</p>
    <div class="study-fields">${Object.entries(currentTitles)
      .map(
        ([k, title]) =>
          `<label>${title}（mA）<input type="number" step="0.001" min="0" name="budget_${k}" placeholder="未知" value="${prev?.budget_ua[k] != null ? prev.budget_ua[k] / 1000 : ""}"></label>`,
      )
      .join("")}</div></details>
    <p role="alert" id="checkError"></p><button type="submit" id="runBoardCheck" class="outline">重新核对</button>
    <div id="boardCheckResult" aria-live="polite">${saved ? reviewReport(saved, plan, items) : ""}</div>
    <button type="button" id="saveBoardCheck" class="primary" hidden>单独保存核对记录</button></form>`,
  );
  const form = $("#boardCheckForm"),
    out = $("#boardCheckResult"),
    save = $("#saveBoardCheck"),
    error = $("#checkError"),
    el = form.elements;
  if (prior) {
    for (const k of ["mount", "access", "first_key"])
      if (el[k]) el[k].value = prior[k];
    el.size.value = prior.size_confirmed ? "yes" : "unknown";
  }
  let approval = null;
  const clear = () => {
    approval = null;
    save.hidden = true;
    out.innerHTML = "";
    error.textContent = "";
  };
  form.oninput = clear;
  async function send(commit) {
    if (busy || !form.reportValidity() || (commit && !approval)) return;
    const mechanical = {
      mount: el.mount.value,
      access: el.access.value,
      first_key: el.first_key?.value || "unknown",
      size_confirmed: el.size.value === "yes",
    };
    const budget_ua = Object.fromEntries(
      Object.keys(currentTitles).map((k) => {
        const item = el[`budget_${k}`];
        return [
          k,
          item.value === "" ? null : Math.round(item.valueAsNumber * 1000),
        ];
      }),
    );
    const entered = [
      ...form.querySelectorAll("#peerMv,.peer-net,.peer-role"),
    ].some((f) => f.value && f.value !== "unknown");
    const answers = {
      mechanical,
      budget_ua,
      peer: entered ? readPeer(form) : null,
    };
    if (!commit) clear();
    lock(true);
    for (const f of el) f.disabled = true;
    try {
      const result = await call("review_board", {
        source,
        plan_id,
        answers,
        approval: commit ? approval : null,
      });
      if (draft?.id !== source) return;
      if (result.saved) {
        if (modal.open && form.isConnected) modal.close();
        await openVersion(source);
        notice("已另存核对记录，未改动 PCB。仍不能下单。");
      } else if (modal.open && form.isConnected) {
        out.innerHTML = reviewReport(result.review, plan, items);
        approval = result.approval;
        save.hidden = false;
        out.scrollIntoView({ block: "start" });
      }
    } catch (e) {
      clear();
      error.textContent = e.message;
    } finally {
      for (const f of el) f.disabled = false;
      lock(false);
    }
  }
  form.onsubmit = (e) => {
    e.preventDefault();
    send(false);
  };
  save.onclick = () => send(true);
}

function layoutSummary(plan) {
  const c = plan.choices;
  return `<p>${c.width} × ${c.height} mm · 接口在${c.header === "top" ? "上" : "下"}边 · ${plan.parts} 件器件 · ${plan.holes.length ? `${plan.holes.length} 个 ${plan.holes[0].drill_um / 1000} mm 非金属化孔` : "不留安装孔"}</p>
    <p>从左到右：${plan.order.map((a) => `${esc(a.label)}（${esc(a.ref)} → ${esc(a.pin)}）`).join("、")}。</p>
    ${plan.missing.length ? `<ul class="caution">${serialList(plan.missing)}</ul>` : ""}`;
}
async function prepareLayout(review_id) {
  if (busy || !draft?.board_plans?.review_ids?.includes(review_id) || !draft.id)
    return;
  const source = draft.id;
  lock(true);
  try {
    const plan = await call("prepare_layout", { source, review_id });
    if (draft?.id !== source) return;
    dialog(
      "生成 PCB 布局副本",
      `<div class="part-form">${layoutSummary(plan)}
      <p>确认后将启动嘉立创 EDA，只在新的工程副本中写入板框、所选孔和器件位置，保存后独立重开核对。原版不变。</p>
      <p>这是布局草案，不布线、不下单。仍须验证实际控制板、插头和安装空间。</p>
      <button type="button" class="primary" id="confirmLayout">确认写入独立副本</button> ${btn("close", "取消", "outline")}</div>`,
    );
    $("#confirmLayout").onclick = async () => {
      if (busy || draft?.id !== source) return;
      modal.close();
      lock(true);
      try {
        await watch(await call("start", { ticket: plan.ticket }));
      } catch (e) {
        notice(e.message + " 请先核对版本，勿重复提交。");
      } finally {
        lock(false);
      }
    };
  } catch (e) {
    notice(e.message);
  } finally {
    lock(false);
  }
}
function layoutCanvas(r) {
  if (r.routed) return routedCanvas(r);
  return `<div class="report idea layout-review" id="idea"><div class="folio">PCB　/　独立重开核对</div>
    <h2>布局已保存，还差布线</h2>
    <p class="design-state">已逐脚核对 ${r.pads} 个焊盘、${r.nets} 个网络。仍有 ${r.ratlines} 条飞线，不能下单。</p>
    ${r.image ? `<figure><img src="${esc(r.image)}" alt="嘉立创 EDA 重开后的 PCB 布局"><figcaption>嘉立创 EDA 重开画面 · 连线是飞线，不是铜箔</figcaption></figure>` : ""}
    ${layoutSummary(r)}
    <details><summary>查看器件与孔位坐标</summary><p>顶视图，左上角为原点，向右、向下，单位 mm。</p><ul>${[...r.positions, ...r.holes].map((b) => `<li>${esc(b.ref)} · (${b.x / 1000}, ${b.y / 1000}) · ${b.drill_um ? `孔径 ${b.drill_um / 1000}` : `顶层 ${b.rotation}°`}</li>`).join("")}</ul></details>
    <p>还未核对走线、回流、制造规则和实物装配。需要改尺寸或安装方式时，请回到原焊盘版本另存一份核对记录。</p>
    ${btn("prepareRoute", "预览自动布线", "primary")} ${btn("sheetFolder", "打开布局工程目录", "outline")}</div>`;
}

async function prepareRoute() {
  if (busy || !draft?.id || !draft.placement || draft.placement.routed) return;
  const source = draft.id;
  lock(true);
  try {
    const r = await call("prepare_route", { source });
    if (draft?.id !== source) return;
    dialog(
      "预览自动布线",
      `<div class="part-form">
      <p>${r.choices.width} × ${r.choices.height} mm · 待连接 ${r.ratlines} 条飞线</p>
      <p>从焊盘位置算出 ${r.segments} 段候选路径。普通信号走顶层，底层留给地线和地铜，不新增过孔。编辑器保存时可能合并或拆分铜段。</p>
      <details><summary>本次走线参数</summary><p>0.2 mm 搜索网格，信号线 10 mil，供电与地线 14 mil。只适用于当前低速操作板，未核实实际供电和外部控制板。</p></details>
      ${r.missing.length ? `<ul class="caution">${serialList(r.missing)}</ul>` : ""}
      <p>确认后仅在新的嘉立创副本中写入。重开后检查铜连接、地铜和设计规则。不会下单。</p>
      <button type="button" id="confirmRoute" class="primary">确认布线并核对副本</button> ${btn("close", "取消", "outline")}</div>`,
    );
    $("#confirmRoute").onclick = async () => {
      if (busy || draft?.id !== source) return;
      modal.close();
      lock(true);
      try {
        await watch(await call("start", { ticket: r.ticket }));
      } catch (e) {
        notice(e.message + " 请先检查已有版本，勿重复提交。");
      } finally {
        lock(false);
      }
    };
  } catch (e) {
    notice(e.message);
  } finally {
    lock(false);
  }
}
function routedCanvas(r) {
  return `<div class="report idea layout-review" id="idea"><div class="folio">PCB　/　独立重开核对</div>
  <h2>已完成布线，待制造检查</h2>
  <p class="design-state">飞线 ${r.before_ratlines} → ${r.ratlines} · ERC ${r.erc_count} 项 · DRC ${r.drc_count} 项</p>
  ${r.image ? `<figure><img src="${esc(r.image)}" alt="嘉立创 EDA 重开后的 PCB 布线"><figcaption>嘉立创 EDA 实际画面 · 不是制板文件</figcaption></figure>` : ""}
  <p>重开后逐脚核对 ${r.pads} 个器件焊盘、${r.nets} 个网络。${r.traces} 段走线，合计 ${r.length_mm} mm，${r.vias} 个过孔。底层只有地线和地铜。</p>
  <details><summary>查看逐网连接</summary><ul>${Object.entries(r.endpoints)
    .map(([name, count]) => `<li>${esc(name)} · ${count} 个端点已连通</li>`)
    .join(
      "",
    )}</ul><p>检查了地线连通和地铜实体。不代表阻抗、电磁兼容或实际供电已经验证。</p></details>
  ${layoutSummary(r)}<p class="caution">还没有完成制造文件、钻孔和实物装配核对，不能下单。</p>
  ${btn("prepareFab", "制造预检", "primary")} ${btn("sheetFolder", "打开布线工程目录", "outline")}</div>`;
}

async function prepareFab() {
  if (busy || !draft?.id || !draft.placement?.routed || draft.fabrication) return;
  const source = draft.id;
  lock(true);
  try {
    const r = await call("prepare_fab", { source });
    if (draft?.id !== source) return;
    dialog(
      "制造预检",
      `<div class="part-form">
      <p>${r.choices.width} × ${r.choices.height} mm · ${r.parts} 件器件 · ${r.mounts} 个安装孔</p>
      <p>在新的嘉立创 EDA 副本导出制板压缩包、物料表和坐标表，再从文件里核对铜层、孔位和每个器件。原工程不会改变。</p>
      ${r.missing.length ? `<ul class="caution">${serialList(r.missing)}</ul>` : ""}
      <p>只在本机核对文件，不选择板厂，不上传、不下单。</p>
      <button type="button" id="confirmFab" class="primary">确认导出并核对</button> ${btn("close", "取消", "outline")}</div>`,
    );
    $("#confirmFab").onclick = async () => {
      if (busy || draft?.id !== source) return;
      modal.close();
      lock(true);
      try {
        await watch(await call("start", { ticket: r.ticket }));
      } catch (e) {
        notice(e.message + " 请先检查已有版本，勿重复提交。");
      } finally {
        lock(false);
      }
    };
  } catch (e) {
    notice(e.message);
  } finally {
    lock(false);
  }
}

function fabCanvas(f, r, article) {
  const b = f.board, a = f.assembly;
  const surface = a.mounting.surface, through = a.mounting.through;
  return `<div class="report idea layout-review" id="idea">
    <div class="folio">PCB　/　制造预检　·　${b.width_mm} × ${b.height_mm} mm</div>
    <h2>文件与布线一致，仍需确认实物条件</h2>
    <p class="design-state">双层板 · ${b.pads} 个焊盘 · ${b.drilled} 个金属化通孔 · ${b.mounts} 个非金属化安装孔</p>
    <p>物料表有 ${a.materials.length} 种物料、${a.parts} 件器件。顶面贴片 ${surface.length} 件（${esc(surface.join("、"))}），插件 ${through.length} 件（${esc(through.join("、"))}）需另行装配。</p>
    <p class="caution">尚未送板厂审核，不能下单。坐标表包含插件，请勿直接作为纯贴片清单。</p>
    ${btn("sheetFolder", "打开制造文件目录", "primary")}
    ${firstArticle(article, r)}
    <details><summary>打样前还要确认</summary><ul>${serialList(f.pending)}</ul></details>
    <details><summary>制板包里核对了什么？</summary>
    <p>板框和钻孔、两面铜层和阻焊、顶层 ${b.paste} 处锡膏开口、丝印格式和飞针网络。顶层 ${b.tracks[0]} 段线，底层 ${b.tracks[1]} 段线和 ${b.spokes} 条热焊盘辐条。不是板厂工艺审核或实物测试。</p>
    ${r.image ? `<figure><img src="${esc(r.image)}" alt="对应的布线工程"><figcaption>来源：布线工程重开图，非板厂制板预览</figcaption></figure>` : ""}
    </details>
    <details><summary>逐件物料与指示灯方向</summary><ul>${a.materials.map((m) => `<li>${esc(m.refs.join("、"))} · ${esc(m.value)} · ${esc(m.code)} · ${esc(m.footprint)}</li>`).join("")}</ul>
    ${a.diodes.map((d) => `<p>${esc(d.ref)}：1 脚正极接 ${esc(d.anode)}，2 脚负极接 ${esc(d.cathode)}。焊接前对照实物标记。</p>`).join("")}</details>
    <details><summary>文件与校验值</summary><p>gerber.zip 为制板包，bom.csv 为物料表，pnp.csv 为全量坐标表。重新打开此版本会复算。</p>
    ${Object.entries(f.sha256).map(([name, hash]) => `<p>${esc(name)} · SHA-256<br><code>${esc(hash)}</code></p>`).join("")}</details>
    </div>`;
}

function firstArticle(a, layout) {
  if (!a || a.unavailable) return '<p class="caution">首板核对资料不完整，不能判断实物条件。</p>';
  const {controller: c, mechanical: m, process: p} = a;
  const state = (v) => ({pending: '待补充', blocked: '需处理', documented: '仅资料匹配'})[v];
  const notes = (items) => items.length ? `<ul>${serialList(items)}</ul>` : '';
  const usage = {load:'接 3.3 V 输出', ground:'共地', out_low:'控制板读入，按下为低', in_high:'控制板输出，高电平亮'};
  const ma = (k) => `${c.needed_ua[k] / 1000} mA`;
  const holes = layout.holes.map((h) => `${h.ref}：(${h.x/1000}, ${h.y/1000})，直径 ${h.drill_um/1000}`).join('；');
  return `<section id="firstArticle"><h3>首板核对</h3>${btn("inspectPcb", "按图纸核对全部封装")}
    ${p.issues.length ? '<p class="caution">插件与制造条件有待解决的问题。先核对孔径和试插，再决定是否打样。</p>' : ''}
    <details><summary>01　控制板与接线 · ${state(c.state)}</summary>
    <p>元件面朝上，排针在${layout.choices.header==='top'?'上':'下'}方。以 1 脚方焊盘为准。先断电核对，不能假设可直插。</p>
    <ul>${c.contacts.map(x=>`<li>${esc(x.pin)} · ${esc(x.net)}${x.action ? ' · '+esc(x.switch)+' '+esc(x.action) : ''}　${esc(usage[x.role])}</li>`).join('')}</ul>
    <p>保守筛查，不是实测：按键 ${ma('vio')}，单灯 ${ma('pin')}，全部灯 ${ma('outputs')}，总余量至少 ${ma('total')}。</p>
    ${notes([...c.conflicts, ...c.missing])}</details>
    <details><summary>02　安装与插拔 · ${state(m.state)}</summary>
    <p>${holes ? '从元件面左上角向右、向下量，单位 mm。'+esc(holes) : '无安装孔，请用绝缘托架并给焊脚留出空间。'}</p>
    ${m.step_sha256 ? `<p>STEP 库模型：排针高出板面 ${esc(String(m.header_mm))} mm，焊脚伸出板底 ${esc(String(m.lead_mm))} mm，不能贴桌放置。${m.gap_mm == null ? '' : `假设 5 mm 支柱，底下余 ${esc(String(m.gap_mm))} mm。`}模拟插拔窗口 ${esc(m.plug_mm.join(' × '))} mm，未含实际线缆弯折和外壳。</p>` : ''}
    ${notes(m.issues)}</details>
    <details><summary>03　工艺与装配 · ${state(p.state)}</summary>
    ${notes(p.issues)}<p>候选：${esc(p.process_candidate)}。最窄走线 ${p.min_track_mm} mm，最小插件焊环 ${p.min_ring_mm} mm，最小插件孔边距 ${p.min_drill_edge_mm} mm。</p>
    <p>物料表不是备货凭证。请核对实时供货、是否代贴、插件由谁焊接，以及实际板厂预览和审核。</p></details></section>`;
}

// Keep every entry in the report and export. Limit DOM work to the visible
// page, sized from the viewport, even when a large board has many findings.
function reportPages(container, rows, render) {
  const pageSize = Math.max(1, Math.ceil(window.innerHeight / (parseFloat(getComputedStyle(container).fontSize) || 1)));
  let start = 0;
  const list = document.createElement('ul');
  const controls = document.createElement('div');
  controls.className = 'actions';
  const label = document.createElement('span');
  label.setAttribute('aria-live','polite');
  const button = (title,change) => {
    const el = document.createElement('button');
    el.type = 'button';
    el.textContent = title;
    el.onclick = () => {
      start += change * pageSize;
      draw();
      container.scrollIntoView({block:'nearest'});
    };
    return el;
  };
  const prev = button('上一页',-1), next = button('下一页',1);
  controls.append(prev, label, next);
  container.append(controls,list);
  function draw() {
    const end = Math.min(start + pageSize, rows.length);
    list.innerHTML = rows.slice(start,end).map(row=>'<li>'+render(row)+'</li>').join('');
    label.textContent = (start+1)+'–'+end+' / '+rows.length;
    controls.hidden = rows.length <= pageSize;
    prev.disabled = !start;
    next.disabled = end >= rows.length;
  }
  draw();
}

// Use text, never a path from the browser. No model, uploads or design writes.
function inspectPcb() {
  const project = draft?.id || base || null;
  dialog('首板核对', `<p class="sub">对照器件图纸和板厂公差，找出可能装不上或焊不牢的地方。只在本机读取，不改变工程。</p>
    <div class="receive-link">${btn('receivePcb',tr('核对收到的 PCB 资料包','Verify PCB packages'),'outline')}<small>${tr('选择 ZIP 和原始回执，也可以比较两个版本。','Select a ZIP and its receipt, or compare two versions.')}</small></div>
    <form id="pcbReviewForm">
      <label>PCB 文件${project ? '（留空核对当前版本）' : ''}<input type="file" id="pcbInput" accept=".epcb2,.json" ${project ? '' : 'required'}></label>
      <small>${project ? '优先使用此版本保存的嘉立创 EDA 回读。旧版缺少尺寸时，改读同版板文件。' : '嘉立创专业版 .epcb2、observe.json 或通用毫米制板数据'}</small>
      <label><input type="checkbox" id="pcbCandidate">按嘉立创双层 FR-4、1.6 mm、1 oz 候选工艺筛查</label>
      <details><summary>添加器件图纸或自定义工艺</summary><p>本地 JSON 规则，按订货号与完整型号匹配。多层板、软板等请使用对应工艺。</p><input id="pcbRules" type="file" accept=".json"></details>
      <button class="primary" type="submit">开始核对</button>
    </form><section id="pcbReport" aria-live="polite"></section>`, 'pcb-review');
  const form = $('#pcbReviewForm'), report = $('#pcbReport');
  const load = async (file, max) => {
    if (!file) return null;
    if (!file.size || file.size > max) throw Error('文件为空或过大：PCB 上限 12 MB，规则上限 512 KB。');
    return new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer());
  };
  form.onchange = () => { report.replaceChildren(); };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const picked = $('#pcbInput').files[0], rule = $('#pcbRules').files[0], candidate = $('#pcbCandidate').checked;
    for (const el of form.elements) el.disabled = true;
    report.textContent = '正在核对本地几何和尺寸…';
    try {
      const raw = await load(picked, 12000000), custom = await load(rule, 512000);
      const r = await call('inspect_pcb', {name: picked ? null : project, raw, custom, candidate});
      const labels = {blocked:'需处理', pending:'缺少依据', checked:'已核对的尺寸'};
      const list = Object.entries(labels).map(([k,label]) => !r.counts[k] ? '' :
        `<details data-report="${k}" ${k==='blocked'?'open':''}><summary>${label} · ${r.counts[k]} 项</summary></details>`).join('');
      report.innerHTML = `<h3>${esc(picked?.name || r.board)} · ${esc(r.source)}</h3>
        ${r.test_only ? `<p role="alert" class="caution">${esc(r.notice)}</p>` : ""}
        <p>${r.layers ? r.layers + ' 层' : '层数待补'} · ${r.components} 件器件 · 匹配图纸 ${r.matched} 件 · ${Object.values(r.pads).reduce((a,b)=>a+b,0)} 个焊盘 · ${r.vias} 个普通过孔</p>
        <p>${r.process ? esc(r.process) : '未套用板厂工艺'}${Object.keys(r.assumptions).length ? '（含候选参数，非实测）' : ''}</p>
        ${list}${r.matched ? `<details data-report="sources"><summary>器件图纸依据 · ${r.matched} 件</summary></details>` : ''}<p class="caution">仅为局部尺寸核对，不代表全板电气、装配或板厂审核通过，不能据此下单。</p>
        <button id="savePcbReport" type="button">保存核对报告</button>`;
      for (const section of report.querySelectorAll('[data-report]')) {
        const key = section.dataset.report;
        if (key === 'sources') reportPages(section, Object.entries(r.sources), ([ref,src])=>esc(ref)+' · '+esc(src));
        else reportPages(section, r.details[key], x=>`<b>${esc(x.location)} · ${esc(x.rule)}</b>　${esc(x.message)}`);
      }
      report.querySelector('#savePcbReport').onclick = () => {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([JSON.stringify(r,null,2)],{type:'application/json'}));
        a.download = (r.test_only ? 'ALECE-TEST-ONLY-' : 'ALECE-PCB-') + r.input_sha256.slice(0,12) + '.json'; a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),10000);
      };
    } catch(e) { report.textContent = e.message; }
    finally { for (const el of form.elements) el.disabled = false; }
  };
}
