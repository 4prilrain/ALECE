"use strict";

// The browser selects parts and assumptions only. It cannot submit nets or approval.
const wireModes = {
  controller: "板载主控",
  parallel: "16 位并口",
  spi: "独立 SPI",
  i2c: "共用 I²C",
};
const wireRoles = {
  supply: "供电",
  ground: "地",
  strap: "模式选择",
  address: "地址",
  alert: "告警上拉",
  internal: "内部节点",
  nc: "留空",
  input: "数字输入",
  output: "数字输出",
  bus: "共用总线",
  analog: "模拟输入",
  debug: "调试与复位",
  clock: "外部主时钟",
};
const volts = (mv) => `${mv / 1000} V`;
const hexAddress = (n) => `0x${n.toString(16).toUpperCase()}`;
const canWire = (row) =>
  row.units?.length && row.binding && !row.binding.unknown.length;
function bindingReport(row, index, guided) {
  if (row.status !== "observed") return "";
  if (!row.units)
    return "<p>这份旧记录没有符号单元信息。请重新查库后再试算接线。</p>";
  const b = row.binding;
  const geometry =
    row.units.length === 1
      ? ""
      : `<details><summary>${row.units.length} 个符号单元 · ${row.units.map((u) => u.count).join(" + ")} 脚</summary><ul>${serialList(row.units.map((u) => `${u.name} · ${u.count} 脚`))}</ul></details>`;
  if (row.controller && guided)
    return "<p>已复核板载主控的 48 个脚号与脚名。</p>";
  if (row.controller)
    return '<p class="host-hint">已核对 48 个脚号与脚名。请从外设的「试算接线」选择这颗板载主控。</p>';
  if (!b) return geometry;
  const details = `<details><summary>逐脚核对 · ${b.aliases.length} 处已登记别名，${b.unknown.length} 处待确认</summary><p>${esc(b.source)}。别名仅适用于这个型号的指定脚号。</p>${b.aliases.length ? `<ul>${serialList(b.aliases)}</ul>` : ""}</details>`;
  return (
    geometry +
    details +
    (canWire(row)
      ? guided
        ? ""
        : btn("wireDialog", "试算接线 · " + wireModes[b.mode], "outline", index)
      : `<p>以下脚名未确认，不能接线：</p><ul class="part-issues">${serialList(b.unknown)}</ul>`)
  );
}

function wireVoltage(label, cls, mv) {
  return `<label>${label} (V)<input class="${cls}" required type="number" min="0" step="0.001" value="${mv / 1000}"></label>`;
}
// Offer the combined trial only when roles have no alternatives. The user can
// still remove a target, choose a different host or cancel before solving.
function combinedSelection(rows) {
  const indices = rows.flatMap((r, index) => (canWire(r) ? [index] : []));
  const hosts = rows.flatMap((r, index) => (r.controller ? [index] : []));
  const modes = indices.map((index) => rows[index].binding.mode);
  if (
    hosts.length !== 1 ||
    !indices.length ||
    new Set(modes).size !== modes.length ||
    (modes.includes("parallel") && modes.includes("spi"))
  )
    return null;
  return {
    slots: indices.map((index) => ({ index })),
    controller: { index: hosts[0], reserve: [] },
  };
}
function wireDialog(value) {
  if (!draft?.parts || busy) return;
  const rows = draft.parts.results;
  const previous = draft.wiring?.settings;
  const fixedScope = !!draft.parts.path;
  const hosts = rows
    .map((r, i) =>
      r.controller
        ? `<option value="${i}">板载 · ${esc(r.part.mpn)}</option>`
        : "",
    )
    .join("");
  const settings =
    value === "edit"
      ? previous
      : {
          io_mv: 3300,
          host_mv: 3300,
          pullups: "local",
          slots: [{ index: Number(value) }],
          ...(value === "combined" ? combinedSelection(rows) : {}),
        };
  if (!settings || !settings.slots.every((s) => canWire(rows[s.index]))) return;
  dialog(
    "试算接线",
    `<form id="wireForm" class="part-form"><p>${fixedScope ? "保留已选的测量点、供电和读数方式。如要改动这些条件，请返回比较接法或补充需求。" : "这些是试算假设，不是已确认的需求。按需添加外设，可重复。共地、同电平直连，模拟前端外接。"}</p>
    <label>谁来读取数据？<select id="wireController"><option value="">主控待定 · 预留排针</option><option value="external">外接主控 · 引到排针</option>${hosts}</select></label>
    ${hosts || fixedScope || !measurementHostEnabled() ? "" : "<p>需要板载主控？请将外设与 C8734 一起查库，再试算接线。</p>"}
    <div id="hostOptions" hidden>
    <p>工作台自动分配引脚，并添加启动、复位、去耦和调试接口。此方案由外部提供 3.3 V，不含固件。</p>
    <label id="hostBus">I²C 目标速率<select id="wireBusKhz"><option value="100">100 kHz</option><option value="400">400 kHz</option></select></label>
    <div id="hostSpi"><div class="wire-pair"><label>SPI 目标时钟<select id="wireSpiKhz">${[500, 1000, 2000, 4000].map((n) => `<option value="${n}">${n / 1000} MHz</option>`).join("")}</select></label>
    <label>每路采样率（次/秒）<input id="wireRate" type="number" min="1" step="1" placeholder="请补充试算值"></label></div>
    <label>采集芯片的独立时钟<select id="wireClock"><option value="0">尚未确认</option><option value="8192000">计划外接 8.192 MHz · 需验证同步</option></select></label>
    <p>试算采样率按完整帧核算；外部时钟需要你另外提供。</p></div>
    <details><summary>预留主控引脚（可选）</summary><label>这些脚留给别的功能<input id="wireReserve" placeholder="例如 PB6 PA5，空格隔开" autocomplete="off"></label></details></div>
    <div class="wire-pair">${wireVoltage("器件数字供电", "wire-io", settings.io_mv)}${wireVoltage("主控接口电平", "wire-host", settings.host_mv)}</div>
    <div id="wireSlots"></div>
    <button id="wireAdd" type="button" class="link">＋ 加一颗</button>
    <label id="wireBus">I²C 上拉<select id="wirePull"><option value="local">板上共用一对 4.7 kΩ（暂定）</option><option value="external">外部已有上拉</option><option value="none">还没有上拉</option></select></label>
    <p>仅在本机计算，不调用模型、不改图。${previous && value !== "edit" ? "试算后将替换当前接线，已保存的版本不变。" : ""}</p>
    <button type="submit" class="primary">检查接线</button></form>`,
    "wire-dialog",
  );
  const form = $("#wireForm"),
    slots = $("#wireSlots");
  const controller = $("#wireController"),
    cfg = settings.controller;
  controller.value = settings.external_host
    ? "external"
    : cfg?.index == null
      ? ""
      : String(cfg.index);
  $("#wireReserve").value = cfg?.reserve.join(" ") || "";
  $("#wireBusKhz").value = String(cfg?.i2c_khz || 100);
  $("#wireSpiKhz").value = String(cfg?.spi_khz || 2000);
  $("#wireClock").value = String(cfg?.clk_in_hz || 0);
  const rate = draft.parts.rate_hz;
  $("#wireRate").value = rate || cfg?.rate_hz || "";
  $("#wireRate").readOnly = !!rate;
  controller.onchange = refresh;
  $("#wirePull").value = settings.pullups;
  const entries = () => Array.from(slots.children);
  const binding = (el) =>
    rows[Number(el.querySelector(".wire-choice").value)].binding;
  function refresh() {
    const all = entries();
    all.forEach((el, i) => {
      el.querySelector("legend").textContent = "U" + (i + 1);
      el.querySelector("button").hidden = fixedScope || all.length === 1;
    });
    $("#wireAdd").hidden = fixedScope;
    const onboard = controller.value !== "" && controller.value !== "external",
      hasSpi = all.some((el) => binding(el).mode === "spi"),
      hasBus = all.some((el) => binding(el).mode === "i2c");
    $("#wireBus").hidden = !hasBus;
    $("#hostOptions").hidden = !onboard;
    $("#hostSpi").hidden = !hasSpi;
    $("#hostBus").hidden = !hasBus;
    $("#wireRate").disabled = !onboard || !hasSpi;
  }
  function add(slot) {
    const el = document.createElement("fieldset");
    el.innerHTML = `<legend></legend><div class="wire-pair"><label>器件<select class="wire-choice">${rows.map((row, i) => (canWire(row) ? `<option value="${i}">${esc(row.part.mpn)} · ${esc(row.part.code)}</option>` : "")).join("")}</select></label><div class="wire-options"></div></div><button type="button" class="link">移除</button>`;
    const choice = el.querySelector("select");
    choice.value = String(slot.index);
    function options(initial) {
      const b = binding(el);
      el.querySelector(".wire-options").innerHTML =
        b.mode === "i2c"
          ? `<label>总线地址<select class="wire-address"><option value="">自动分配</option>${b.addresses.map((n) => `<option value="${n}">${hexAddress(n)}</option>`).join("")}</select></label>`
          : wireVoltage(
              "模拟供电",
              "wire-analog",
              initial?.analog_mv ?? b.default_mv,
            );
      if (initial?.address != null)
        el.querySelector(".wire-address").value = String(initial.address);
      refresh();
    }
    choice.onchange = () => options();
    el.querySelector("button").onclick = () => {
      el.remove();
      refresh();
    };
    slots.append(el);
    options(slot);
  }
  settings.slots.forEach(add);
  if (fixedScope) {
    controller.disabled = true;
    for (const input of form.querySelectorAll(
      ".wire-host,.wire-io,.wire-choice",
    ))
      input.disabled = true;
  }
  $("#wireAdd").onclick = () =>
    add({
      index: Number(slots.lastElementChild.querySelector(".wire-choice").value),
    });
  form.onsubmit = (e) => {
    e.preventDefault();
    const mv = (el) => Math.round(el.valueAsNumber * 1000);
    const slots = entries().map((el) => ({
      index: Number(el.querySelector(".wire-choice").value),
      analog_mv: el.querySelector(".wire-analog")
        ? mv(el.querySelector(".wire-analog"))
        : null,
      address: Number(el.querySelector(".wire-address")?.value) || null,
    }));
    calculateWiring({
      io_mv: mv(form.querySelector(".wire-io")),
      host_mv: mv(form.querySelector(".wire-host")),
      pullups: $("#wirePull").value,
      ...(controller.value === "external"
        ? { external_host: true }
        : controller.value !== ""
          ? {
              controller: {
                index: Number(controller.value),
                reserve: $("#wireReserve")
                  .value.toUpperCase()
                  .split(/[ ,，;；\s]+/u)
                  .filter(Boolean),
                i2c_khz: Number($("#wireBusKhz").value),
                spi_khz: Number($("#wireSpiKhz").value),
                clk_in_hz: $("#hostSpi").hidden
                  ? 0
                  : Number($("#wireClock").value),
                rate_hz:
                  $("#hostSpi").hidden || rate
                    ? 0
                    : Number($("#wireRate").value),
              },
            }
          : {}),
      slots,
    });
  };
}
async function calculateWiring(settings) {
  if (busy || !draft?.parts) return;
  const source = draft.save_key || draft.id;
  modal.close();
  lock(true);
  try {
    const update = await call("plan_wiring", { source, settings });
    draft = { ...draft, ...update };
    delete draft.id;
    delete draft.active_sheet;
    delete draft.pad_review;
    delete draft.board_plans;
    const w = draft.wiring;
    const selectedParts = w.graph.chips.map((c) => esc(c.mpn)).join("、");
    turns.push({
      reply:
        `<p><strong>${selectedParts}</strong></p>` +
        (w.state === "blocked"
          ? `<p class="caution">${w.errors.map(esc).join("<br>")}</p>`
          : `<p>已列出 ${w.graph.chips.reduce((total, c) => total + c.pins.length, 0)} 个引脚的接法，${w.interfaces.connected} 根信号已配对，${w.interfaces.pending.length} 根待接主控。请复核接线草案，未生成图纸。</p>`),
    });
    if (!base) {
      sessionStorage.setItem("version", "new");
      renderFrame();
      showCanvas();
    }
  } catch (e) {
    turns.push({
      reply: `<p class="caution preview-error" role="alert">${esc(e.message)} 原方案未变。</p>`,
    });
  } finally {
    renderChat();
    lock(false);
    if (base && $("#next details")) $("#next details").open = true;
    $(".wiring-sheet")?.scrollIntoView({ block: "start" });
  }
}
function wireTable(title, headers, rows) {
  const tr = (values, tag) =>
    `<tr>${values.map((v) => `<${tag}>${esc(v)}</${tag}>`).join("")}</tr>`;
  return `<details><summary>${esc(title)}</summary><table><thead>${tr(headers, "th")}</thead><tbody>${rows.map((values) => tr(values, "td")).join("")}</tbody></table></details>`;
}
function wireSummary(chip) {
  if (chip.mode === "controller")
    return `<div class="wire-path"><span>3.3 V</span><i></i><b>${esc(chip.ref)}</b><i></i><span>SWD 调试</span></div>`;
  const count = (role) => chip.pins.filter((p) => p.role === role).length;
  const analog = new Set(
    chip.pins.filter((p) => p.role === "analog").map((p) => p.net),
  ).size;
  const signals = count("bus")
    ? `${count("bus")} 根总线`
    : `${count("input")} 入 / ${count("output")} 出`;
  return `<div class="wire-path"><span>${analog ? `模拟端口 × ${analog}` : "传感器"}</span><i></i><b>${esc(chip.ref)}</b><i></i><span>${signals}</span></div>`;
}
function linkReport(w) {
  const g = w.graph,
    status = w.interfaces,
    links = g.links || [];
  const groups = [...new Set(links.map((l) => l.resource))];
  const buses = groups
    .map((name) => {
      const items = links.filter((l) => l.resource === name);
      const targets = [
        ...new Set(items.flatMap((l) => l.ends.map((e) => e.split(".")[0]))),
      ];
      return `<div class="wire-path"><span>${esc(g.controller)}</span><i></i><b>${esc(name)}</b><i></i><span>${targets.map(esc).join(" · ")}</span></div>`;
    })
    .join("");
  const rates = status.rates
    .map((r) => {
      const fmt = (n) =>
        Number(n).toLocaleString("zh-CN", { maximumFractionDigits: 6 });
      const speed = r.wire_bps
        ? `每秒至少 ${fmt(r.wire_bps)} 位`
        : "缺少完整采样条件，未核算吞吐";
      return `<p><b>${esc(r.ref)}</b> · 每帧 ${r.words} × ${r.width} 位，${speed}${r.clock_hz && r.wire_bps ? `，占 ${fmt(r.clock_hz / 1000000)} MHz SPI 的 ${fmt((r.wire_bps / r.clock_hz) * 100)}%` : ""}。未计额外命令和软件延迟。</p>`;
    })
    .join("");
  return `<div class="module-links"><div class="link-counts"><span><b>${status.connected}</b> 板内配对</span><span><b>${status.pending.length}</b> 待接主控</span><span><b>${status.external.length}</b> 计划外引</span></div>${buses}${rates}
 ${
   links.length
     ? wireTable(
         "核对板内信号 · " + links.length,
         ["信号", "主控引脚", "方向", "外设脚号"],
         links.map((l) => [
           l.net,
           `${l.pin} · ${g.controller}.${l.pad}`,
           { input: "→ 外设", output: "← 外设", bus: "双向" }[l.role],
           l.ends.join("、"),
         ]),
       )
     : w.settings.external_host
       ? "<p>按选择引至排针。未验证外部主控、线缆和时序。</p>"
       : "<p>引到排针不代表已连接主控。电源和地另列。</p>"
 }
 </div>`;
}
function wiringReport(w, saved, pending, trial) {
  if (!w) return "";
  const g = w.graph,
    blocked = w.state === "blocked";
  const parts = g.chips
    .map(
      (
        c,
      ) => `<article><h4>${esc(c.ref)} · ${esc(c.mpn)} <span>${wireModes[c.mode]} ${c.address == null ? "" : hexAddress(c.address)}</span></h4>
    ${wireSummary(c)}
    ${wireTable(
      `查看 ${c.pins.length} 脚的接线`,
      ["脚号", "库名", "作用", "网络"],
      c.pins.map((p) => [
        p.number,
        p.label,
        wireRoles[p.role],
        p.net ?? "不连接",
      ]),
    )}</article>`,
    )
    .join("");
  const rails = Object.entries(g.rails_mv)
    .map(([name, mv]) => `<span>${esc(name)} <b>${volts(mv)}</b></span>`)
    .join("");
  const passives = [
    ...g.capacitors.map((c) => [
      c.ref,
      c.nf >= 1000 ? c.nf / 1000 + " µF" : c.nf + " nF",
      c.a,
      c.b,
      c.anchor,
    ]),
    ...g.pullups.map((p) => [
      p.ref,
      p.ohms / 1000 + " kΩ",
      p.a,
      p.b,
      p.a.endsWith("_AL") ? "告警" : "共用",
    ]),
    ...(g.bias || []).map((p) => [
      p.ref,
      p.ohms / 1000 + " kΩ",
      p.a,
      p.b,
      "启动下拉",
    ]),
  ];
  const ports = Object.entries(g.ports);
  return `<section class="parts-sheet wiring-sheet" data-state="${blocked ? "blocked" : "review"}"><h3>接线草案 · ${blocked ? "有冲突" : "待复核"}</h3>
    <p>${trial ? `这部分包含 ${g.chips.length} 颗芯片，靠两根信号线传递读数。` : `${g.chips.length} 颗器件 · ${w.host_lines} 根${!g.controller && g.chips.some((c) => c.mode === "spi") ? "数字信号线（含外部时钟）" : "主控信号线"} · ${ports.filter(([, role]) => role === "analog").length} 个模拟端口`}</p>${linkReport(w)}
    <div class="wire-rails">${rails}<span>主控 <b>${volts(w.settings.host_mv)}</b></span></div>
    ${blocked ? `<ul class="part-issues" role="alert">${serialList(w.errors)}</ul>` : ""}
    ${!blocked && !saved && !pending ? btn("prepareSheet", "预览原理图方案", "primary") : ""}
    ${!trial || workMode === "pro" ? btn("wireDialog", "调整接线条件", "outline", "edit") : ""}
    ${parts}${wireTable(
      "板外信号 · " + ports.length,
      ["信号", "用途", "状态"],
      ports.map(([net, role]) => [
        net,
        wireRoles[role],
        w.interfaces.pending.includes(net) ? "待接主控" : "计划外引",
      ]),
    )}
    ${wireTable(`电容 ${g.capacitors.length} 颗 · 电阻 ${g.pullups.length + (g.bias?.length || 0)} 颗`, ["位号", "暂定值", "网络 A", "网络 B", "靠近"], passives)}
    <h4>假设与待确认项</h4><ul>${serialList(w.notes)}</ul><p>这份接线表只覆盖所选器件，未核验整板时序、性能和布局。不能直接用于生产。</p></section>`;
}

function sheetReview(d) {
  const r = d.active_sheet;
  if (!r) return "";
  return `<section class="sheet-review"><h3>局部原理图 · 已重开核对</h3><p>${r.sections} 个分区 · ${r.parts} 件 · ${r.nets} 个网络 · ${r.terminals} 个端点（含 ${r.nc} 个留空）</p>
 <button type="button" class="sheet-preview" data-act="sheetZoom" aria-label="放大原理图"><img src="${esc(r.image)}" alt="嘉立创 EDA 重开后导出的原理图"></button>
 <p>${r.warnings.length ? "ERC 警告：" + r.warnings.map((w) => esc(w.rule) + " × " + w.count).join("，") : "ERC 未报告错误或警告。"} 仅核对局部接线，不代表整机可用。</p>
 ${btn("sheetZoom", "放大查看", "outline")} ${d.pad_review ? "" : btn("sheetFolder", "打开工程目录", "outline") + " " + btn("preparePads", "核对 PCB 焊盘", "primary")}</section>`;
}
function sheetZoom() {
  const r = draft?.active_sheet;
  if (!r) return;
  dialog(
    "嘉立创 EDA · 原理图回读",
    `<div class="sheet-pan"><button type="button" aria-label="切换实际尺寸"><img src="${esc(r.image)}" alt="原理图，点击切换实际尺寸"></button></div>`,
    "sheet-zoom",
  );
  const toggle = modal.querySelector(".sheet-pan button");
  toggle.onclick = () => toggle.classList.toggle("native");
}
function assignButtons(io) {
  const fields = Array.from({ length: io.keys }, (_, i) => {
    const assignment = io.assignments?.[i] || "";
    const control = io.choices.length
      ? `<select required><option value="">请选择用途</option>${io.choices.map((v) => `<option value="${esc(v)}" ${v === assignment ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`
      : `<input required placeholder="填写简短用途" value="${esc(assignment)}">`;
    return `<label>按钮 ${i + 1} · KEY${i + 1} · J1 第 ${i + 3} 脚${control}</label>`;
  });
  dialog(
    "确认按钮与用途",
    `<form id="ioLabels" class="part-form"><p>请逐个指定按钮用途。名称将写入原理图，不会自动编写控制板程序。不同按钮请用不同名称。</p>${fields.join("")}<p role="alert" class="caution"></p><button class="primary" type="submit">检查图纸方案</button> ${btn("close", "取消", "outline")}</form>`,
  );
  $("#ioLabels").onsubmit = (e) => {
    e.preventDefault();
    const names = Array.from(e.target.querySelectorAll("input,select"), (el) =>
      el.value.trim(),
    );
    if (
      names.some((v) => !v) ||
      new Set(names.map((v) => v.toLowerCase())).size !== names.length
    ) {
      e.target.querySelector("[role=alert]").textContent =
        "请给每个按键指定不同的用途。";
      return;
    }
    modal.close();
    prepareSheet(names);
  };
}
async function prepareSheet(assignments = null) {
  if (busy || !draft) return;
  const io = draft.io_trial?.check ? draft.io_trial : null;
  if (!io && (draft.wiring?.state !== "review" || draft.active_sheet)) return;
  if (io && !assignments) return assignButtons(io);
  const source = draft.save_key || draft.id;
  lock(true);
  try {
    const proposal = await call(
      "prepare_sheet",
      io ? { source, assignments } : { source },
    );
    const purpose = io
      ? `<ul>${assignments.map((label, i) => `<li>KEY${i + 1} · J1.${i + 3} → ${esc(label)}</li>`).join("")}</ul>${portResult(io.check)}`
      : "";
    const headers = proposal.headers
      .map(
        (h) => `<li><b>${esc(h.ref)}</b> · ${h.pins.map(esc).join(" / ")}</li>`,
      )
      .join("");
    dialog(
      "确认绘制局部原理图",
      `<div class="part-form"><p>按本轮试算绘制 ${proposal.sections} 个分区，共 ${proposal.parts} 件。${proposal.controller ? `板载 ${esc(proposal.controller.ref)} · STM32F103C8T6，${proposal.controller.links.length} 根板内信号。` : ""}以下是拟增加的排针，从 1 脚起依次排列：</p><ol class="sheet-ports">${headers}</ol>${purpose}<p>排针仅表达逻辑接线，不保证高速性能。${io ? "按键低有效，灯高有效。假设外部供电和信号均为 3.3 V，主控及其程序不在本图中。" : draft.parts?.path ? measurementLimits(draft.measurement) : proposal.controller ? "需要外部电源及前端，未验证固件和持续传输。" : "外部供电、主控、前端及散热等不在本图中。"}请复核接线假设、库中别名及元件额定值。</p><p>确认后会在独立的嘉立创工程绘制、保存并重开核对。不会改原版、绘制 PCB 或下单。</p><button type="button" id="drawSheet" class="primary">确认绘制原理图</button> ${btn("close", "取消", "outline")}</div>`,
    );
    $("#drawSheet").onclick = async () => {
      if (busy || source !== (draft?.save_key || draft?.id)) return;
      modal.close();
      lock(true);
      try {
        const job = await call("start", { ticket: proposal.ticket });
        await watch(job);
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

// Measurement choices are tied to the current model plan, never to chat input
// or defaults. Submit a route ID only; library IDs and pinouts stay server-side.
function measurementLimits(m) {
  const other = m.pending.length
    ? `另外还需核实：${m.pending.map(esc).join("、")}。`
    : "";
  const triggers = m.conditions.length
    ? `仍要用程序或外部设备实现：${m.conditions.map(esc).join("；")}。`
    : "";
  return `只核对测量部分的接线，不含电源转换、程序或执行装置。${m.items.some((i) => i.code === "C49851") ? "还需另配分流电阻，不能直接接入被测回路。" : ""}${triggers}${other}`;
}
function measurePower(m) {
  return `${m.assumed ? "暂按" : "按需求中的"} ${volts(m.mv)} 外部稳压供电，通信电平相同。${m.conversion ? "原来的供电方式仍保留，需要另外核对稳压，不能直接接入。" : ""}`;
}
function measurementView(d) {
  const m = d.measurement;
  if (!m) return "";
  const route = m.paths.find((p) => p.id === d.parts?.path);
  const gaps = route ? d.parts.gaps : m.problems;
  const used = route && d.wiring?.state === "review";
  const blocked = route && d.wiring?.state === "blocked";
  return `<section class="measure-view">
  <div class="folio">${ic("inspect")} 测量部分 · ${blocked ? "接线有冲突" : used ? "接法已选" : gaps.length ? "先核对条件" : "可试算"}</div>
  <h3>${m.items.map((i) => esc(i.name)).join(" + ") || "检查测量要求"}${route ? ` → ${esc(route.title)}` : ""}</h3>
  ${gaps.length ? `<ul class="caution">${serialList(gaps)}</ul>` : `<p>${measurePower(m)}</p>`}
  ${used ? `<p>${route.id === "onboard" ? "主控与传感器在板内连接。调试插针不能直接输出测量结果。" : "外接读数口 J1，先核对控制板供电和信号。"}</p>` : ""}
  ${used && d.bus_link ? `<p>从 1 脚起：${d.bus_link.order.map((net) => ({ VIO: "供电", GND: "地", SDA: "数据", SCL: "时钟" })[net]).join("、")}。对照 ALECE 分线板输出端（未核对地址、上拉与总负载）：</p>${portResult(d.bus_link)}` : ""}
  <p>${measurementLimits(m)}</p>
  <details ${m.items.length ? "" : "hidden"}><summary>为什么选这些器件</summary>${m.items.map((i) => `<div><b>${esc(i.name)} · ${esc(i.mpn)}</b><p>你说「${esc(i.quote)}」 · 方案第 ${i.block} 项「${esc(d.architecture.plan.blocks[i.block - 1].name)}」</p><p>${esc(i.caveat)}</p></div>`).join("")}</details>
  ${m.paths.length ? btn("measureDialog", used ? "重新比较接法" : "比较测量接法", used ? "outline" : "primary") : btn("correct", "补充使用条件", "outline")}</section>`;
}
function measurementHostEnabled() {
  return !env.settings.options.controllers.some((row) => row.model === "STM32F103C8T6" && !row.enabled);
}
function measureDialog() {
  if (busy || !draft?.measurement?.paths.length) return;
  const m = draft.measurement;
  const paths = m.paths.filter((p) => p.id !== "onboard" || measurementHostEnabled());
  dialog(
    "由谁读取测量结果？",
    `<form id="measureForm">
    <p>${esc(m.items.map((i) => i.name).join("、"))} · ${measurePower(m)}</p>
    ${paths.length === m.paths.length ? "" : "<p>板载读数方案使用的 STM32F103C8T6 已停用，可在设置 → 器件优选中重新启用。</p>"}
    ${paths.map((p) => `<label><input type="radio" name="way" value="${esc(p.id)}" required><span><b>${esc(p.title)}</b><strong>约 ${p.count} 件</strong><small>${esc(p.tradeoff)}</small></span></label>`).join("")}
    <p>件数只比较这部分板上用料，不含板外设备，不是报价。${measurementLimits(m)}</p>
    <details><summary>查看选型依据</summary>${m.items.map((i) => `<p>${esc(i.name)} · ${esc(i.mpn)}<br>${esc(i.caveat)}</p>`).join("")}<p>若由板载主控读数，另用 STM32F103C8T6，暂按 100 kHz 总线时钟试算。测量芯片和主控需先查库核对。</p></details>
    <p class="sub">${env.eda ? `使用独立空白工程查嘉立创器件库。无需再次请求模型，不画图。${draft.parts ? "本次将替换当前候选和接线，已保存版本不变。" : ""}` : "需要安装嘉立创 EDA 专业版 CLI 并登录后才能查库。"}</p>
    <div class="actions"><button class="primary" type="submit" disabled>查库并试算接线</button>${btn("close", "先不选", "outline")}</div></form>`,
    "measure-dialog",
  );
  const form = $("#measureForm"),
    run = form.querySelector('[type="submit"]');
  form.onchange = () => {
    run.disabled = !env.eda || !form.querySelector("input:checked");
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    if (!run.disabled) lookupParts("measurement");
  };
}

// Interface checks share the numbered pin view, not electrical assumptions.
function portResult(check) {
  const note = {
    pending: "还需另一端资料",
    blocked: "不能直连",
    crossed: "不能按位置直接插接",
    matched: "所填脚序、方向与电平相符，不代表实物已验证",
  }[check.state];
  return `<div class="port-result" data-state="${esc(check.state)}">
    <strong>${note}</strong>
    ${check.issues.length ? `<ul class="caution">${serialList(check.issues)}</ul>` : ""}
    ${check.mapping.length ? `<p>本板 → 另一端：${check.mapping.map((m) => `${esc(m.net)} ${esc(m.local)} → ${esc(m.peer)}`).join("　")}</p>` : ""}
  </div>`;
}
function ioAction(io) {
  const ready =
    io.check &&
    io.check.state !== "blocked" &&
    io.actions.every((a) => a.state === "found");
  if (io.problems.length) return btn("correct", "补充接线条件", "outline");
  return io.check
    ? btn(
        "peerDialog",
        io.peer ? "修改控制板资料" : "对照控制板脚位",
        "outline",
      ) +
        (ready
          ? " " +
            btn(
              "prepareSheet",
              io.assignments ? "改用途并另绘副本" : "预览局部原理图",
              "primary",
            )
          : " " + btn("correct", "补充使用条件", "outline"))
    : btn("checkIO", "核对器件和接法", "primary");
}
function ioView(d) {
  const io = d.io_trial;
  if (!io) return "";
  const roles = {
    load: "从控制板取电",
    ground: "共地",
    out_low: "按下为低，送到控制板输入",
    in_high: "接控制板输出，高电平驱动",
  };
  return `<section class="measure-view io-view">
    <div class="folio">${ic("inspect")} 操作板 · ${io.problems.length ? "先核对条件" : io.check ? "局部接线试算" : "可试算"}</div>
    <h3>${esc(io.keys)} 个按钮 + ${esc(io.lights)} 个指示灯</h3>
    ${io.actions.length ? `<p>对照方案文字，未验证板外程序或按键编号：</p><ul>${io.actions.map((a) => `<li>${esc(a.label)} · ${{ found: "已提到", missing: "尚未核实", conflict: "有冲突" }[a.state]}</li>`).join("")}</ul>` : ""}
    ${
      io.problems.length
        ? `<ul class="caution">${serialList(io.problems)}</ul>`
        : `<p>仅试算按钮和灯。假设外接控制板提供稳压 3.3 V、电平相同，各用一根信号线。按键动作与灯的联动由板外程序决定。</p>
    ${
      io.check
        ? `<p>J1 从 1 脚起：</p><ol>${io.port.pins.map((p) => `<li><b>${esc(p.net)}</b>　${roles[p.role]}${p.role === "out_low" && io.assignments ? " · " + esc(io.assignments[Number(p.net.slice(3)) - 1]) : ""}</li>`).join("")}</ol>
    ${portResult(io.check)}
    <details><summary>查看器件、极性与接线</summary>
      <ul>${io.bom.map((r) => `<li>${esc(r.code)} · ${esc(r.mpn)} × ${esc(r.qty)} · ${esc(r.pads)} 焊盘/件</li>`).join("")}</ul>
      <ul>${serialList(io.connections)}</ul>
      <p>全部按下时上拉电流合计约 ${esc(io.pressed_ma)} mA。忽略红灯压降和元件公差，所有灯同时驱动的名义电流上界合计 ${esc(io.drive_bound_ma)} mA。未核对亮度、驱动能力、额定值及机械匹配。</p>
    </details>
    <details><summary>${io.cases.length} 种独立信号组合 · 非程序仿真</summary>
      <p>只计算按键电平与外部给定驱动，1 为高、0 为低；不表示按键必然点亮某个灯。</p>
      <p>${io.port.pins
        .slice(2)
        .map((p) => esc(p.net))
        .join(" / ")}</p>
      ${io.cases.map((row) => `<p>${esc(row.levels.join(" / "))}　按下：${esc(row.pressed.join("、") || "无")}　驱动：${esc(row.driven.join("、") || "无")}</p>`).join("")}
    </details>`
        : `<p>采用常开按键、10 kΩ 上拉和 1 kΩ 串联红色指示灯。确认后分两批查询嘉立创器件库，不绘图。</p>`
    }`
    }
    ${ioAction(io)}</section>`;
}
function peerFields(io) {
  const roles = {
    unknown: "未确认",
    supply: "提供电源",
    ground: "地",
    in_low: "输入 · 低有效",
    in_high: "输入 · 高有效",
    out_low: "输出 · 低有效",
    out_high: "输出 · 高有效",
  };
  const choices = (values, selected) =>
    Object.entries(values)
      .map(
        ([k, v]) =>
          `<option value="${esc(k)}" ${selected === k ? "selected" : ""}>${esc(v)}</option>`,
      )
      .join("");
  const names = Object.fromEntries(io.port.pins.map((p) => [p.net, p.net]));
  return `    <p>请看另一端的资料，从 1 脚起填写。KEY 对应按键，LED 对应灯。方向从控制板看，不确定就留空。供电与信号电平不同时请留空。</p>
    <label>供电与信号电平（V）<input type="number" id="peerMv" min="0" step="0.001" list="peerVoltages" placeholder="未知或不一致请留空" value="${io.peer?.mv ? io.peer.mv/1000 : ""}"></label>
    <datalist id="peerVoltages"><option value="1.8"></option><option value="3.3"></option><option value="5"></option></datalist>
    ${io.port.pins
      .map((_, i) => {
        const pin = io.peer?.pins[i];
        return `<div class="peer-pin"><label>${i + 1} 脚 · 信号<select class="peer-net">${choices({ "": "空缺或其他", ...names }, pin?.net)}</select></label>
        <label>控制板职责<select class="peer-role">${choices(roles, pin?.role)}</select></label></div>`;
      })
      .join("")}
    <p>仅适用同脚数接口，不能把多余脚位或空位跳过。不会调用模型或重新查库。</p>
`;
}
function readPeer(form) {
  const pins = Array.from(form.querySelectorAll(".peer-pin"), (row, i) => ({
    net: row.querySelector(".peer-net").value || `NC${i + 1}`,
    role: row.querySelector(".peer-role").value,
  }));
  const mv = Math.round(Number(form.querySelector("#peerMv").value)*1000);
  return { mv, pins };
}
function peerDialog() {
  const io = draft?.io_trial;
  if (busy || !io?.check) return;
  dialog(
    "对照外接控制板",
    `<form id="peerForm" class="part-form">
${peerFields(io)}
    <button type="submit" class="primary">核对脚位</button> ${btn("close", "取消", "outline")}</form>`,
  );
  $("#peerForm").onsubmit = (e) => {
    e.preventDefault();
    const { mv, pins } = readPeer(e.target);
    modal.close();
    checkIO({ mv, pins });
  };
}
async function checkIO(peer = null) {
  if (busy || !draft?.io_trial) return;
  const source = draft.save_key || draft.id;
  lock(true);
  $("#next").textContent = peer
    ? "正在按引脚逐个核对…"
    : "正在分两批查询器件和核对焊盘，未修改图纸…";
  try {
    const update = await call("check_io", { source, peer });
    draft = { ...draft, ...update };
    delete draft.id;
    delete draft.active_sheet;
    delete draft.pad_review;
    delete draft.board_plans;
    if (!base) sessionStorage.setItem("version", "new");
    turns.push({
      reply: `<p>${peer ? "已根据你填写的控制板资料重新核对。" : "器件符号与焊盘已核对，尚未绘图。"}</p>${portResult(draft.io_trial.check)}`,
    });
    if (!base) {
      renderFrame();
      showCanvas();
    }
  } catch (e) {
    turns.push({
      reply: `<p role="alert" class="caution preview-error">${esc(e.message)}<br>原方案未变。</p>`,
    });
  } finally {
    renderChat();
    lock(false);
  }
}
