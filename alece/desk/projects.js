"use strict";
const projectNames = {
  product: "交互整机",
  study: 'PCB 初版',
  interface: "数字信号缓冲子板",
  sheet: "局部原理图",
  pads: "PCB 焊盘核对",
  layout: "PCB 布局副本",
  route: "PCB 布线副本",
  fab: "制造预检",
  circuit: "自定义电路",
  keys: "按键输入板",
  chain: "无源信号链",
  bus: "I²C 扩展板",
  station: "环境站主板",
  idea: "设计草案",
};
const moduleType = (obj) =>
  ["keys", "chain", "bus", "circuit", "interface"].includes(obj?.kind);
const serialList = (list) =>
  list.map((s) => "<li>" + esc(s) + "</li>").join("");
const flow = (items) =>
  '<div class="module-flow">' +
  items
    .map((s, i) => "<span><small>0" + (i + 1) + "</small>" + esc(s) + "</span>")
    .join("<i></i>") +
  "</div>";
function circuitView(d) {
  const { nets, outputs, points, chords = [] } = d.analysis;
  const rows = Object.entries(nets)
    .map(
      ([net, ends]) =>
        `<div class="rail"><b>${esc(net)}</b><span>${ends.map((end) => `<code>${esc(end)}</code>`).join("")}</span></div>`,
    )
    .join("");
  const head = outputs.map((n) => `<th scope="col">${esc(n)}</th>`).join("");
  const values = [...points, ...chords]
    .map(
      ([label, ...numbers]) =>
        `<tr><th scope="row">${esc(label)}</th>${numbers.map((n) => `<td>${Number(n)} V</td>`).join("")}</tr>`,
    )
    .join("");
  return `${d.analysis.tests?.length ? `<section class="circuit-tests"><h3>从接线算出的结果</h3><ul>${serialList(d.analysis.tests)}</ul><small>按理想直流、高阻负载估算，未验证按键抖动与实物。</small></section>` : ""}<div class="net-list">${rows}</div><h3>输出会怎样变化？</h3><div class="dc-table" tabindex="0"><table><thead><tr><th>条件</th>${head}</tr></thead><tbody>${values}</tbody></table></div><p class="dc-note">理想直流估算，非实测。初始时所有输入为 0 V、按键松开；每行只改变列出的条件。按高阻负载、电容充稳后计算，不能判断频响和瞬态。</p>`;
}
function readyStudy(d) {
  return !current() && env?.eda && !d?.alignment?.blocked && !d?.wiring && !d?.io_trial && !d?.active_sheet && !d?.parts?.path && d?.delivery?.study;
}
function plainDesign() {
  return workMode === 'standard' || workMode === 'super';
}
function designProblem(message) {
  // Keep the explanation with the current idea. Do not send it as a new user turn.
  draft.designIssue = message;
  delete draft.ticket;
  delete draft.auto_draw;
  delete draft.auto_study;
}
function studyIntro(s, layers) {
  if (layers > 2) return layers + ' 层 PCB 需按实际器件的引脚核对接线，再预览整板方案。';
  if (s.type === 'placement' && plainDesign()) return '零件已查好，接下来我会检查它们能否一起工作。';
  return s.type === 'bridge'
    ? s.count + ' 路无感三相驱动，每路独立供电、6 只功率管。' + (s.shared ? '共用调速指令，各自反馈转速。' : '每路单独调速。') + '可以直接生成原理图和 PCB 初版。'
    : '可以让模型按器件库的真实脚号设计接线，也可以先预排封装。';
}
function supplyReview(supply) {
  if (!supply) return "";
  if (supply.status === "failed")
    return '<p class="caution" role="alert">供电核对未完成，禁止下单或上电。</p>';
  const limits = (supply.loads || []).filter(x => x.status === "blocked");
  const thermal = (supply.loads || []).filter(x => Number.isFinite(x.reference_rise_c)).map(x =>
    `<p>${esc(x.regulator)} · ${esc(x.model)} 按供电能力 ${Number(x.minimum_source_ma)} mA 和标称压差估算损耗 ${Number(x.dissipation_at_capacity_mw)} mW。手册参考板温升约 ${x.reference_rise_c.toFixed(1)} °C，实际板温待测。</p><small>${esc(x.note)}</small>`).join("");
  return limits.length
    ? `<div class="caution" role="alert"><strong>供电核对未通过，禁止下单或上电。</strong>
       ${limits.map(x => x.blockers ? `<ul>${serialList(x.blockers)}</ul>` : `<p>${esc(x.regulator)} 按 ${Number(x.minimum_source_ma)} mA 供电能力估算，压差损耗 ${Number(x.dissipation_at_capacity_mw)} mW，达到或超过封装上限 ${Number(x.package_absolute_max_mw)} mW。</p>`).join("")}
       <small>${esc(supply.note)}</small></div>`
    : '<p class="caution">还需核对供电、发热和实际功能，暂勿下单或上电。</p>' +
      (thermal ? '<details><summary>供电与温升估算</summary>' + thermal + '</details>' : '');
}
function floatingReview(pins, checks, rows) {
  if (pins?.status === "failed")
    return '<p class="caution">浮脚与接线记录未能核对。</p>';
  if (!rows.length && !checks) return "";
  const total = Number(pins?.float_count);
  const erc = "ERC 提示有 " + total + " 个浮脚" + (total ? "，需逐项复核" : "");
  let heading = erc;
  let explanation = "";
  if (checks) {
    const covered = checks.ends.filter(end => end.state === "floating" && end.matches).length;
    const missing = checks.unassessed.length;
    if (checks.float_count !== total || covered + missing !== total)
      return '<p class="caution" role="alert">专用开路脚复核与 ERC 数量不一致，请检查工程记录。</p>' +
        '<ul>' + rows.join("") + '</ul>';
    heading = "专用开路脚复核 · " + erc;
    if (total) heading += " · 原模型已核对 " + covered + " 个，未覆盖 " + missing + " 个";
    explanation = '<p>已对照重开工程中的引脚。标记为不连接或后来接通的引脚不计入浮脚，实际电平仍需测量。</p>' +
      (missing ? '<p class="caution">原模型未覆盖的浮脚有 ' + esc(checks.unassessed.join("、")) + '。</p>' : '');
  }
  return '<details class="float-review"><summary>' + esc(heading) + '</summary>' +
    explanation + (rows.length ? '<ul>' + rows.join('') + '</ul>' : '') + '</details>';
}
function engineeringReview(report) {
  const pins = report.pins;
  const caps = report.bypass || {};
  const gaps = report.implementation_gaps || [];
  const paths = (report.headphone_paths || []).map(c =>
    c.ref + "." + c.pin + " → " + c.capacitor + " " + c.nominal_uf + " µF → " + c.resistor +
    " " + c.ohms + " Ω → " + c.jack + " " + c.terminal + " · " +
    c.load_examples.map(x => x.load_ohm + " Ω 时 " + x.corner_hz + " Hz / " + x.passband_db + " dB").join("，"));
  const rows = Object.entries(pins?.groups || {}).map(([title, names]) =>
    '<li><strong>'+esc(title)+'</strong><br>'+esc(names.join('、'))+'</li>');
  const idle = Object.entries(pins?.output_setup?.groups || {}).filter(([,names]) => names.length)
    .map(([title,names]) => title + " · " + names.join("、"));
  const dispositions = Object.entries(pins?.dispositions || {}).map(([name, rule]) =>
    name + " (" + rule.label + ") · " +
    (rule.kind === "input_pulldown" && pins.input_setup !== "source" ? "板外无连接，所需固件下拉配置尚未核实" : rule.action) + " · " +
    (rule.kind === "input_pulldown" ? "乐鑫硬件设计指南 GPIO 章节" : rule.source));
  const path = item => item ? item.mm+' mm，'+item.vias+' 个过孔' : '未追到完整线段';
  const positions = caps.status === "failed" ? [] : Object.entries(caps).map(([ref, item]) =>
    ref+' · '+item.value+' → '+item.pin+' · 直线 '+item.mm+' mm · 引脚走线 '+path(item.feed)+' · 接地走线 '+path(item.ground));
  return (gaps.length ? '<div class="caution" role="alert"><b>方案与实接电路有差异</b><ul>'+serialList(gaps)+'</ul></div>' : '') +
    (report.control_panel && !report.control_panel.revised ? '<p>'+esc(report.control_panel.label)+'</p>' : '') +
    (report.corrected_notes?.length ? '<ul>'+serialList(report.corrected_notes)+'</ul>' : '') +
    (report.superseded_notes?.length ? '<details><summary>查看与实接不符的原始备注</summary><p>接线以最终核对结果为准。原备注中的其他风险仍需复核。</p><ul>'+serialList(report.superseded_notes)+'</ul></details>' : '') +
    (paths.length ? '<details><summary>耳机输出和低频衰减估算</summary><ul>'+serialList(paths)+'</ul><p>按标称电容、理想电压源和纯电阻负载估算截止频率及通带电压增益。未计驱动器内阻、直流偏置、实际耳机阻抗和频响，须实测。</p></details>' : '') +
    floatingReview(pins, report.model_readback?.open_checks, rows) +
    (idle.length ? '<details><summary>未用通道与固件配置</summary><ul>'+serialList(idle)+'</ul><p>已比对源码和接线。尚未烧录，不能据此排除上电和复位时的风险。依据为 '+esc(pins.output_setup.source)+'。</p></details>' : '') +
    (pins?.required_bias?.length ? '<div class="caution" role="alert"><b>上电偏置未确认，旧版工程暂勿打样或上电</b><ul>'+serialList(pins.required_bias)+'</ul></div>' : '') +
    (pins?.other_rules?.length ? '<p class="caution">其他 ERC 提示待核对 · '+esc(pins.other_rules.join("、"))+'</p>' : '') +
    (pins?.input_setup === "unverified" ? '<p role="alert" class="caution">有 '+pins.firmware_pins.length+' 个未接引脚依赖固件下拉，配套源码尚未核实。请勿据此上电。</p>' : '') +
    (pins?.markers?.length ? '<details><summary>已标记不连接的引脚 · '+pins.markers.length+'</summary><p>'+esc(pins.markers.join("、"))+'</p>' +
      (dispositions.length ? '<ul>'+serialList(dispositions)+'</ul>' : '') +
      (Object.values(pins.dispositions || {}).some(item => item.kind === "input_pulldown")
        ? '<p>内部下拉需配套固件实际运行后才生效。未烧录，不能据此推断实物电平。</p>' : '') + '</details>' : '') +
    (caps.status === "failed" ? '<p class="caution">局部电容位置未能核对。</p>' :
      positions.length ? '<details><summary>去耦和复位电容位置与走线</summary><ul>'+serialList(positions)+'</ul><p>从焊盘中心沿实际线段追至对应器件，仅统计平面线长，不计铺铜和过孔深度。尚未验证回流阻抗。</p></details>' : '');
}
function firmwareReview(info) {
  if (info?.scope === "sound") {
    const route = info.route;
    return '<p>按键触发合成短音，可同时发声。按住不连发，未烧录或实测。</p>' +
      '<details><summary>查看按键音色和输出接口</summary><ul>' + serialList(info.actions) + '</ul><p>' +
      esc(route.ref + ' · ' + route.output.join('/') + ' → ' + route.jack + '，左右同声。') +
      '</p><p>数字限幅固定，未提供音量调节。请先用假负载核实音量、供电和插拔瞬态，勿佩戴耳机试机。</p></details>';
  }
  if (info?.scope === "controls") {
    const lamps = Object.entries(info.outputs).map(([ref, p]) =>
      ref + " · " + p.pin + " " + (p.active_level ? "高" : "低") + "电平点亮，经 " + p.series +
      " 限流，电流上界估算 " + p.upper_ma + " mA，亮度待实测");
    const pairs = Object.entries(info.lamp_pairs || {}).map(([key, light]) =>
      "按住 " + key + " 点亮 " + light + "，松开熄灭。");
    const sameStep = info.event_mode === 'combined'
      ? '同一轮中会处理全部已消抖的按下和松开，按最终状态更新灯光。'
      : '定时到期优先，每轮按输入顺序处理一个有效事件。';
    return '<p>按键与指示灯程序，未烧录或实测。'+sameStep+'</p><details><summary>查看按键动作与定时</summary><ul>' +
      serialList([...pairs, ...info.actions, ...lamps]) + '</ul><p>箭头指向下一状态。未列的按键动作不改变状态，按住不会连续触发。</p></details>';
  }
  if (info?.scope === "unavailable" || info?.status === "failed")
    return '<p class="caution">无法核实固件输入，未生成可用固件。</p>';
  return '<p>固件仅供输入诊断，不自动烧录。' + esc(info?.reason || '产品功能尚未实现') + '。</p>';
}
function billReview(reviews) {
  if (!Array.isArray(reviews) || !reviews.length) return "";
  const rows = [];
  for (const review of reviews) {
    const model = review.usage?.[0]?.returned || review.model || "未调用";
    const status = review.status === "applied" ? "已修订物料，接线另行核对" : "本轮未采纳";
    rows.push(model + " · " + status);
    for (const problem of review.problems || []) rows.push(problem.issue);
    if (review.status === "applied") {
      for (const row of review.response.findings) rows.push("第 " + row.issue + " 项 · " + row.action);
    } else if (review.reason) {
      rows.push(review.reason === "request_limit" ? "本轮请求额度用完，未继续复核。" : review.reason);
    }
  }
  return '<details class="bill-review"><summary>原模型物料复核 · ' + reviews.length + ' 轮</summary><ul>' + serialList(rows) + '</ul></details>';
}
function draftEvidence(entry, first) {
  const notes = [];
  if (first && entry.local?.uncompiled) {
    notes.push("初稿未通过网表编译。以下按原始逐脚表检查，后续修订须重新编译。");
    for (const [net, pins] of Object.entries(entry.local.single_nets || {})) {
      notes.push("单端网络 " + net + " 仅接 " + pins.join("、") + "。");
    }
    for (const issue of entry.local.issues || []) notes.push("初稿问题 · " + issue);
    for (const gap of entry.local.gaps || []) notes.push("初稿缺项 · " + gap);
  }
  if (entry.reviewed_feedback && entry.usage?.length)
    notes.push("本轮已将上轮退回原因和原接线交回原模型复核。");
  if (!["blocked", "rejected"].includes(entry.status)) return notes;
  const proposed = table => Object.entries(table).map(([pin, net]) => pin + "=" + net).join("、");
  const feedback = entry.feedback;
  for (const [ref, row] of Object.entries(feedback?.same_net || {}))
    notes.push("未采用的接法 · " + ref + " 原接 " + proposed(row.before) + "，提议改为 " +
      proposed(row.proposed) + "，" + row.fault + "。");
  for (const row of feedback?.proposed_paths || []) {
    if (row.faults.length)
      notes.push("未采用的接法 · " + proposed(row.proposed) + "。核对结果 · " + row.faults.join("。"));
  }
  const revisit = feedback?.previous_open_pins?.revisit;
  if (revisit?.length) notes.push("开路判断需重新核对的脚有 " + revisit.join("、") + "。");
  return notes;
}
function originalModelReview(reviews, adjustments, readback) {
  if (!Array.isArray(reviews) || !reviews.length) return "";
  const addressHex = value => "0x" + value.toString(16).toUpperCase().padStart(2, "0");
  const label = {
    applied: "已采纳修订", reviewed: "已复核原接线", blocked: "发现尚未解决的冲突",
    unavailable: "未收到有效复核", rejected: "未采纳修订", skipped: "本轮额度已用完，未调用复核"
  };
  const last = reviews.at(-1);
  const accepted = ["reviewed", "applied"].includes(last.status);
  const count = reviews.reduce((sum, item) => sum + (item.usage?.length || 0), 0);
  const title = "原模型复核 · " + (label[last.status] || "未完成") + " · " + count + " 次请求";
  const lines = reviews.map((entry, index) => {
    const usage = entry.usage?.[0];
    const heading = [`第 ${index + 1} 轮`, usage?.returned || entry.model,
      label[entry.status] || "未完成", usage ? `输入 ${usage.input_tokens ?? "未知"} · 输出 ${usage.output_tokens ?? "未知"} tokens` : ""].filter(Boolean);
    const notes = draftEvidence(entry, !index || reviews[index - 1].source !== entry.source);
    if (entry.status === "unavailable" && entry.reason === "length") {
      notes.push("本轮回复达到长度上限，未应用任何片段。");
    } else if (entry.reason && entry.reason !== "request_limit") notes.push("原因 · " + entry.reason);
    if (["applied", "reviewed", "blocked"].includes(entry.status)) {
      for (const row of Array.isArray(entry.response?.coverage) ? entry.response.coverage : []) {
        if (!row || typeof row.evidence !== "string") continue;
        const source = {user: "用户原话", design: "设计选择", test: "验证条件"}[row.origin];
        const origin = source ? source + (row.quote ? "「" + row.quote + "」" : "") + " · " : "";
        const stage = entry.status === "applied" ? "复核时的原稿" : "复核记录";
        notes.push("验收项 " + row.check + " · " + stage + " · " + origin + row.evidence);
        if (row.extra) notes.push("未实现的附加设想 · " + row.extra + "。原始验收记录和用户要求均保留。");
        if (Array.isArray(row.trace) && row.trace.every(v => typeof v === "string")) {
          notes.push("初稿依据 · " + row.trace.join("、"));
        }
      }
      for (const row of Array.isArray(entry.response?.findings) ? entry.response.findings : []) {
        if (!row || typeof row.problem !== "string" || typeof row.action !== "string") continue;
        const name = row.kind === "verify" ? "待核实" : row.kind === "block" ? "冲突" : "模型发现";
        notes.push(name + " · " + row.problem + " " + row.action);
      }
    }
    if (["applied", "reviewed"].includes(entry.status)) {
      for (const [ref, item] of Object.entries(entry.wired_supplement || {})) {
        const observed = readback?.wired_supplement?.[ref];
        const status = observed ? "重开后已核对 " + observed.length + " 个引脚。" : "接线已一同复核，绘图后核对焊盘。";
        notes.push(ref + " · 同轮补件 " + item.code + " · " + item.purpose + "。" + status);
      }
      if (entry.response.open_checks?.length) {
        const scope = entry.draft_checks >= 4 ? "原稿开路脚" : "专用开路脚";
        notes.push("原模型已逐脚判断 " + entry.response.open_checks.length + " 个" + scope + "的风险。" +
          (readback ? "重开后的 ERC 对照见下方。" : "绘图后将与 ERC 对照，保留原始告警。"));
      }
      for (const calc of entry.response.supply_checks || []) {
        notes.push(calc.ref + " · 原模型按标称输入复算，与独立计算一致。扣除稳压所需压差后余量 " +
          calc.headroom_mv + " mV，距输入上限 " + calc.input_margin_mv + " mV，按供电能力估算耗散 " +
          calc.power_mw_at_capacity + " mW。带载温升待测。");
      }
      for (const level of entry.response.indicator_levels || []) {
        const levelName = level.active === 1 ? "高" : "低";
        const proved = readback?.indicator_levels?.[level.ref];
        const decision = level.decision === "correct" ? "原模型已纠正点亮电平的说明" : "原模型核对了点亮电平";
        const measured = proved ? "重开后已核对控制脚、灯和限流电阻的 " + proved.ends.length + " 个端点。" : "绘图后将再次核对焊盘。";
        const trial = Number.isInteger(level.low_ak) && Number.isInteger(level.high_ak)
          ? "断开灯时，低、高两种输出的正负极电平差分别为 " + level.low_ak + "、" + level.high_ak + "（逻辑电平试算）。" : "";
        notes.push(level.ref + " · " + decision + "。" + level.pin + " 输出" + levelName +
          "电平点亮，经 " + level.series + " 限流。" + trial + measured + "亮度与上电状态待实测。");
      }
    }
    if (entry.status === "applied") {
      if (entry.indicator_branches) {
        for (const [ref, branch] of Object.entries(entry.indicator_branches)) {
          const confirmed = readback?.indicator_branches?.[ref];
          const state = confirmed ? "重开后已核对焊盘与网络" : "逐脚表已核对，绘图后复查";
          notes.push(ref + " · 原稿限流电阻并联的问题已修订。" + branch.series +
            " 与灯串联，控制端 " + branch.output + "。" + state + "，亮度与电流仍待实测。");
          if (confirmed) {
            notes.push(ref + " · 按电源上限和电阻下限复算的保守电流上界为 " +
              confirmed.upper_ma + " mA。原模型的文字估算保留在复核记录中。");
          }
        }
      }
      for (const change of entry.response.changes) {
        const target = entry.compiled[change.pin] ?? (change.after === "@disabled_output"
          ? "无外接网络，备用输出须保持关闭" : change.after === "@physical_nc"
          ? "实查为空脚，信号已成对移出" : "内部弱下拉，采样待测");
        notes.push(`${change.pin} · ${change.before} → ${target} · ${change.role}`);
      }
      for (const cap of entry.response.keycaps || []) {
        const face = cap.shape === "round" ? "直径 " + cap.width_mm : cap.width_mm + " × " + cap.height_mm;
        notes.push("原模型键帽方案 · " + cap.refs.join("、") + " · " + face + " mm，中心距 " +
          cap.pitch_mm + " mm。" + cap.reason);
      }
      if (entry.response.program?.length) notes.push("已核对修订后的按键、指示与定时动作。");
      if (entry.response.voices?.length) notes.push(`原模型补全了 ${entry.response.voices.length} 个操作键的短音定义。实物声音和输出安全仍需核实。`);
      for (const row of entry.response.sample_states || []) {
        const from = row.bias === "internal" ? "内部偏置" : row.bias;
        const key = row.switch === "none" ? "不外接按键" : "接 " + row.switch;
        notes.push(`原模型推演 · ${row.pin} 由${from}确定电平，${key}。维护键松开时预计为 ${row.released}，按住时预计为 ${row.held}。实际电平待测。`);
      }
      for (const change of entry.response.declare_signals || []) {
        notes.push(change.pin + " · 补充 USB " + change.side + " 声明，主控侧网络 " + change.net + "。");
      }
      for (const change of entry.response.physical_signals || []) {
        const target = change.controller === "fixed" ? "硬件固定电平" : change.controller;
        notes.push(`${change.pin} · 保留板端接线，固件信号对应 ${target}。`);
      }
      for (const change of entry.response.withdraw_signals || []) {
        notes.push(change.pin + " · 撤回 " + change.label + " 的固件信号声明，保留原接线 " + change.net + "。");
      }
      for (const change of entry.response.rebind_signals || []) {
        notes.push('固件声明修订 · ' + change.pin + ' 保留原接线。' + change.net + ' 改由 ' + change.target + ' 连接 ' + change.peer + '。');
      }
      if (entry.passive_review && entry.status === "applied") {
        const part = entry.passive_review;
        notes.push(`${part.ref}（${part.code}）· 原用途为${part.original_role}。${part.address.pin} 仍接 ${part.address.net}，原模型选择将 ${part.open} 接入 ${part.sample} 的独立偏置支路。按键和启动时序待实测。`);
        for (const state of entry.response.selector_states || []) {
          notes.push(`${state.pin} · 参考电源脚 ${state.supply_pin}，七位地址 ${addressHex(state.address_7bit)}。${part.sample} 在 ${state.switch} 松开时预计为 ${state.released}，按下时预计为 ${state.held}，须实测。`);
        }
      }
      if (entry.direct_selector) {
        for (const part of [entry.direct_selector, entry.direct_selector.alias].filter(Boolean)) {
          const choice = entry.response.selector_decision?.find(c => c.ref === part.ref);
          if (choice?.decision !== "withdraw") continue;
          notes.push(`原模型撤回无负载的电阻 ${part.ref}（${part.code}）。选址脚 ${choice.pin} 仍与参考电源脚 ${choice.supply_pin} 同接 ${choice.original_net}，七位地址 ${choice.address_bits}（${addressHex(choice.address_7bit)}）。`);
        }
      }
      for (const decision of entry.response.header_decision || []) {
        notes.push(decision.ref + " · 已撤回临时排针申请，信号直接接到主控已有焊盘。" + decision.reason);
      }
      for (const edit of entry.light_response?.light_edits || []) {
        notes.push(edit.ref + " · 在状态 " + edit.states.join("、") + " 点亮。" + edit.reason);
      }
      for (const edit of entry.event_response?.event_edits || []) {
        const when = edit.edge === "press" ? "按下" : "松开";
        const action = edit.action === "keep_waiting" ? "保持原计时进度" : "重新开始等待";
        notes.push("状态 " + edit.state + " · " + when + edit.key + " 时" + action + "。" + edit.reason);
      }
      for (const row of entry.response.output_stage || []) {
        notes.push(`放大级修订 · ${row.ref}（${row.mpn}）· ${row.reason} ${row.verification}`);
      }
      for (const part of entry.added_caps || []) {
        notes.push(`${part.pin} · 新增 ${part.ref}（${part.code}，${part.nominal}）对地去耦 · ${part.source}`);
      }
      for (const part of entry.selected_parts || []) {
        notes.push(`${part.pin} · 原模型为 ${part.ref} 改选 ${part.before} → ${part.after}（${part.nominal}）。上电及按键复位时序待实测。参考资料 ${part.source}`);
      }
      for (const part of entry.added_pulls || []) {
        notes.push(`${part.pin} · 原模型新增 ${part.ref}（${part.code}，${part.nominal}）上拉至 ${part.rail}。采样波形与下载待实测。依据 ${part.source}`);
      }
    }
    const changes = entry.local_edits;
    if (changes?.allocations?.length || changes?.pin_repairs?.length) {
      notes.push("本地检查另行分配 " + changes.allocations.length + " 个端点，修订 " + changes.pin_repairs.length + " 组接线。");
    }
    return "<p><b>" + esc(heading.join(" · ")) + "</b></p>" +
      (notes.length ? "<ul>" + serialList(notes) + "</ul>" : "");
  });
  const names = {indicator_repairs:"指示灯限流",power_repairs:"供电",contact_repairs:"触点",
    download_repairs:"下载支路",data_repairs:"数据支路"};
  const counts = Object.entries(adjustments || {}).map(([key,count]) => names[key] + " " + count + " 项");
  const local = counts.length ? "<p>绘图前本地检查另行修订了" + esc(counts.join("、")) + "。</p>" : "";
  if (readback) {
    const matches = readback.endpoints.filter(item => item.matches).length;
    const added = readback.additions.length;
    const result = [];
    if (matches) result.push(`原理图、PCB 和焊盘回读一致的修订端点共 ${matches} 处。`);
    if (readback.shared_sample) {
      const link = readback.shared_sample.connection;
      result.push(`下载键 ${link.switch} 和上拉电阻 ${link.pull} 仍接在 ${link.primary}，${link.sample} 无外接网络。已核对全部 ${readback.shared_sample.ends.length} 个端点，仍需实测上电和下载时序。`);
    }
    if (readback.reset_contact) {
      const reset = readback.reset_contact.connection;
      result.push(`复位键 ${reset.switch} 与 ${reset.sample} 的偏置和复位触点回读一致，波形待测。`);
    }
    if (readback.board_declarations) {
      result.push(`已逐一核对 ${Object.keys(readback.board_declarations.mapping).length} 个板端物理脚与主控声明或固定电平。`);
    }
    for (const item of readback.withdrawals || []) {
      result.push(item.pin + " · 撤回声明后，已核对供电连接 " + item.original + "（工程网名 " + item.actual + "）。");
    }
    for (const row of readback.checks || []) {
      const ends = row.ends.map(v => v.pin + "=" + (v.actual || "NC") +
        (!v.matches ? "（复核后有变化）" : v.edited ? "（已修订）" : ""));
      result.push("验收项 " + row.check + " · 实际焊盘 " + ends.join("、"));
    }
    if (readback.checks?.length) result.push("这些记录只确认引用的端点。按键手感、实际输出和供电表现等仍需实测。");
    for (const move of readback.migrations || []) {
      result.push(`已重开核对 · ${move.from} 空置，${move.net} 已迁至 ${move.to}（${move.label}），对端仍为 ${move.peer}（${move.terminal}）。`);
    }
    for (const move of readback.rebindings || []) {
      result.push('已重开核对 · ' + move.from + ' 保留 ' + move.original + '，' + move.net + ' 由 ' + move.to + '（' + move.label + '）连接 ' + move.peer + '。');
    }
    if (readback.protection) {
      const pair = readback.protection;
      result.push(pair.port + " 至 " + pair.ref + " 的保护通道已逐脚回读。两路数据独立，需实测正反插、下载和静电防护。");
      for (const [side, branch] of Object.entries(pair.branches)) {
        result.push(side + " · 接口侧 " + branch.external.pins.join("、") + "。主控侧 " + branch.internal.pins.join("、") + "。");
      }
    }
    if (readback.open_checks) {
      const pins = readback.open_checks;
      result.push("专用开路脚复核 · ERC 仍有 " + pins.float_count + " 个浮脚。开路与实物可用性须分别验证。");
      for (const end of pins.ends) {
        const status = end.state === "floating" ? "ERC 浮脚" : end.state === "marked" ? "不连接标记" : "已接 " + end.actual;
        result.push(end.pin + "（" + end.label + "）· " + status + " · " + end.action + " · " + end.source);
      }
      if (pins.unassessed.length) result.push("模型判断未覆盖的浮脚，仍须复核 " + pins.unassessed.join("、"));
    }
    if (readback.native_console) {
      const port = readback.native_console;
      result.push(port.port + " 的 USB 串口数据脚已经实查，D−、D+ 依次为 " + port["D-/D+"].join("、") + "。未接出独立串口，实物识别与下载待测。");
    }
    if (readback.rails) {
      for (const [pin, label] of Object.entries(readback.rails.branches)) {
        const caps = Object.keys(readback.rails.sites).filter(r => readback.rails.sites[r] === pin);
        result.push(`已沿实际供电路径回读 ${pin}（${label}），局部去耦 ${caps.join("、")}。有效容量与纹波待测。`);
      }
    }
    for (const [pin, row] of Object.entries(readback.straps?.bias || {})) {
      result.push(`已回读专用采样脚 ${pin}（${row.label}），经 ${row.pull} 接 ${row.rail}。启动及熔丝状态待核实。`);
    }
    if (readback.direct_selector) {
      const fixed = readback.direct_selector.connection;
      const nets = [...new Set(Object.values(fixed.bus_pins))];
      result.push(`已重开核对，工程中没有撤回的 ${[fixed.ref, fixed.alias_ref].filter(Boolean).join("、")}。选址脚 ${fixed.pin} 与 ${fixed.supply_pin} 同接 ${fixed.net}，总线 ${nets.join("、")} 的 ${Object.keys(fixed.bus_pins).length} 个端点均与复核一致。上电后仍须实测选址电平和地址 ${addressHex(fixed.address)} 的总线应答。`);
    }
    if (readback.firmware_pins === "matched") result.push("固件引脚分配与已复核的实际焊盘一致。尚未烧录。");
    if (readback.output_revision) result.push(readback.output_revision.actual);
    if (readback.panel) {
      const panel = readback.panel;
      const pos = panel.positions;
      result.push("PCB 回读 · " + pos.controls + " 个操作键，" + pos.recessed + " 个维护键。" +
        (pos.min_pitch_mm == null ? "" : "操作键最小中心距 " + pos.min_pitch_mm + " mm。") +
        (panel.assembly === "matched" ? "FreeCAD 回读的键帽形状与尺寸一致，干涉结果另列。" : "尚未完成 FreeCAD 键帽核对。") +
        "手感和实际配合仍需试装。");
    }
    if (readback.onboard) result.push("已核实撤回的排针未加入工程，板载支路逐脚回读一致。" +
      readback.onboard.links.map(link => link.pin + " 经 " + link.net + " 接 " + link.parts.join("、")).join("。"));
    if (readback.supply) result.push("已回读供电入口、稳压器和负载的 " + readback.supply.ends.length + " 个脚号及焊盘。");
    if (readback.audio) result.push("耳机两路隔直、串阻、插座及闲置输出已逐脚回读。" +
      (readback.driver === "matched" ? "固件仅启用已接通的输出组，实际静音及插拔待测。" : "待核对固件是否保持闲置输出关闭。"));
    for (const item of readback.materials || []) {
      result.push(item.ref + "（" + item.mpn + "，" + item.code + "）已在原理图和 PCB 中核对型号，并回读 " + item.ends.length + " 个脚号及对应焊盘。");
    }
    if (readback.removed?.length) result.push("已核实撤销的冲突物料未再使用原位号。" + readback.removed.join("、"));
    if (readback.shared_usb) result.push(readback.shared_usb.port + " 同口受电和原生 USB 下载。已回读正反插触点及相关器件焊盘，带载供电、枚举与下载待实测。");
    for (const item of readback.declarations || []) {
      result.push("USB " + item.side + " 专用脚 " + item.pin + " 的声明与实接网络 " + item.actual + " 一致，仍须实测。");
    }
    if (added) result.push(`在原生工程内核对了 ${added} 个新增器件的料号和接线。`);
    for (const part of readback.selections || []) {
      result.push(`${part.ref}（${part.code}，${part.mpn}，${part.nominal}）已在原理图、PCB 和焊盘回读中核对 ${part.pin} 及电阻两端。仍需实测复位时序。`);
    }
    for (const part of readback.pulls || []) {
      result.push(`${part.pin} · 已在原理图和 PCB 核对 ${part.ref}（${part.code}，${part.nominal}），回读主控焊盘和电阻两端，确认上拉至 ${part.rail}。`);
    }
    if (readback.changed_after_review.length) result.push("模型复核后另有改动，需核对 " + readback.changed_after_review.join("、"));
    if (readback.action_table === "matched") result.push("固件动作表与原模型复核后的设计一致。");
    else if (readback.action_table) result.push("尚未在实际固件中核对修订后的动作。");
    if (result.length) lines.push("<p><b>绘图后核对</b></p><ul>" + serialList(result) + "</ul>");
  }
  return '<details class="original-review"><summary>' + esc(title) + '</summary>' +
    lines.join("") + local + (accepted ? (readback
      ? '<p>绘图后已核对工程记录。实际供电、功能与装配仍需实板验证。</p>'
      : '<p>以上是绘图前的设计复核。实际接线以重新编译和工程回读为准，仍需实板验证。</p>') :
      '<p class="caution">本轮原模型复核未通过。仅保留独立检查结果和发现的问题。</p>') + '</details>';
}
function portReview(access) {
  if (!access) return "";
  if (access.status !== "review")
    return '<p class="caution">接口朝向或板边位置未核实。请在原生工程中检查封装和插接方向。</p>';
  const edge = { left: "左侧", right: "右侧", top: "上侧", bottom: "下侧" };
  const items = Object.entries(access.ports).map(([ref, p]) =>
    ref + " · " + p.mpn + "（" + p.code + "）从" + edge[p.edge] + "插入。顶面 " +
    p.rotation_deg + "°，封装原点距对应板边 " + p.inset_mm + " mm。"
  );
  return items.length ? '<details class="usb-review port-review"><summary>接口插入方向 · 顶面俯视</summary><ul>' +
    serialList(items) + '</ul><p>已按系统库封装基准与重开坐标核对。插头净空和行程还需试装。</p></details>' : "";
}
function outputReview(report) {
  if (!report) return "";
  const flags = report.requested;
  const usb = report.usb_copper;
  const traces = Object.entries(usb?.ports || {}).flatMap(([ref, pair]) =>
    Object.entries(pair).flatMap(([side, t]) => {
      const details = (which, t) => {
      const ground = t.ground_projection;
      const projection = ground?.status === "review"
        ? `底层地铜填充范围外 ${ground.outside_mm} mm` : "未核实地铜投影";
      const span = ground?.full_width_projected === true
        ? ` · 全线宽投影在地铜内，距边界 ${ground.boundary_margin_mm} mm，距孔 ${ground.hole_margin_mm} mm`
        : ground?.full_width_projected === false ? " · 全线宽下的地铜覆盖不足" : "";
      const layers = t.layers.map(n => n === 1 ? "顶层" : "底层").join("、");
      return `${ref} ${side} ${which} · ${t.net} · ${t.total_mm} mm · ${layers} · ${t.vias} 个过孔 · ${projection}${span}`;
      };
      return t.series ? [details("接口侧", t), details(`${t.series.ref} ${t.series.value} 主控侧`, t.series.controller)] : [details("", t)];
    }));
  const pairs = Object.entries(usb?.ports || {}).flatMap(([ref, pair]) => {
    const a = pair["D-"], b = pair["D+"];
    if (!a || !b) return [ref + " 未取得完整的数据对测量。"];
    const difference = (label, x, y) => {
      const mm = Math.abs(x.total_mm - y.total_mm).toFixed(4);
      const vias = Math.abs(x.vias - y.vias);
      const layers = x.layers.join() === y.layers.join() ? "所用铜层相同" : "所用铜层不同，请复查";
      return `${ref} ${label} · 两网总长相差 ${mm} mm，过孔数相差 ${vias}，${layers}。`;
    };
    return a.series && b.series
      ? [difference("接口侧", a, b), difference("主控侧", a.series.controller, b.series.controller)]
      : [difference("接口", a, b)];
  });
  const electrical = billReview(report.bill_reviews) + originalModelReview(report.model_reviews, report.local_adjustments, report.model_readback) + supplyReview(report.supply) + engineeringReview(report) + portReview(report.port_access) + (usb?.status === "failed"
    ? '<p class="caution">接口铜线核对未完成。</p>'
    : traces.length ? `<details class="usb-review"><summary>接口走线待核对</summary><p>USB 分网总长含支线，总长差不能用于判断端到端等长。</p><ul>${serialList([...pairs, ...traces])}</ul><p>${esc(usb.note)}</p></details>` : "");
  if (!flags || (!flags.case && !flags.firmware)) return electrical;
  if (!report.verified)
    return electrical + '<p class="caution" role="alert">附加文件或检查记录缺失、已变化，不能沿用原结果。PCB 单独核对。</p>';
  const labels = { case: "外壳设计", case_check: "FreeCAD 装配检查", firmware: "固件源码", compile: "固件编译" };
  const states = { generated: "已生成", unavailable: "未找到本机工具，仅保留源文件", blocked: "缺少源文件，未执行", failed: "未完成", collision: "检测到干涉", screened: "装配初筛未发现阻断项，仍需试装", compiled: "已编译，未烧录" };
  if (report.results.firmware?.scope === "input_diagnostic") {
    labels.firmware = "输入诊断源码";
    labels.compile = "输入诊断编译";
  }
  const rows = Object.entries(report.results).map(([key, r]) =>
    `${labels[key]} · ${states[r.status] || "待核对"}`);
  if (report.results.firmware?.scope === "input_diagnostic")
    rows.unshift("仅完成输入诊断，产品功能尚未实现。");
  if (report.results.case?.reason === 'no_routed_copper')
    rows.push("布线未生成铜线，无法核对板边与支柱净距，外壳和装配检查未完成。");
  if (report.results.compile?.recovery)
    rows.push("编译器首次运行时崩溃，已用相同源码在新目录自动复编一次。两次日志均在 outputs/firmware/build.log。");
  if (report.case_recovery === "verified")
    rows.push("已单独补齐外壳，文件在 case-recovery/case。原始结果和固件保持不变。");
  if (report.case_recovery === "incomplete")
    rows.push("补齐记录不完整或文件已经变化。原始结果和固件仍单独保留。");
  if (report.results.case?.guide) {
    const folder = report.case_recovery === "verified" ? "case-recovery" : "outputs";
    rows.push("装配图和操作顺序见 " + folder + "/case/" + report.results.case.guide + "，可离线查看或打印。");
    if (!flags.case_check) rows.push("本次仅生成外壳设计源文件，未做 FreeCAD 装配检查。");
    if (!flags.firmware) rows.push("未生成固件，操作编号仅用于定位。");
    else if (!flags.compile) rows.push("未启用编译，固件状态仅对应源码生成。");
  }
  if (report.historical_fit)
    rows.push("旧版装配记录缺少嘉立创打印公差复核。仅保留原始结果，请勿据此生产。");
  if (report.timing_warning)
    rows.unshift("旧版固件未通过当前动作检查，请勿烧录。" + report.timing_warning);
  if (report.can_recover_case)
    rows.push("三维模型下载中断。可从工程副本单独补齐外壳，保留原 PCB 和固件。");
  for (const [ref, model] of Object.entries(report.results.case?.model_files || {})) {
    if (model.from === "cache") rows.push(ref+" 已使用来源和文件内容均核对过的本机三维模型。");
  }
  for (const [a, b, v] of report.results.case_check?.overlaps || [])
    rows.push(`${a} 与 ${b} 静态交叠 ${v} mm³`);
  const fit = report.results.case_check;
  if (fit?.case_mm) rows.push(`外壳设计外形 ${fit.case_mm.join(" × ")} mm，实际配合待核对。`);
  if (fit?.process) {
    const {pcb, measured_mm: dims, centered_min_mm: min} = fit.process;
    rows.push(`含按键及接口的外形 ${fit.overall_mm.join(" × ")} mm，不含线缆和紧固件。按嘉立创树脂分件打印估算，主壁厚 ${dims.wall_mm} mm，通孔直径 ${dims.printed_hole_mm} mm。`);
    rows.push(`按板厚 ${pcb.thickness_range_mm.join("–")} mm 预留。上盖支柱与板面间需 ${fit.shim_count} 处绝缘垫片，模型厚约 ${fit.shim_mm} mm。请逐处实测选厚，勿强行压紧。`);
    if (dims.key_count) rows.push(`键帽单边间隙 ${dims.key_side_gap_mm} mm。按尺寸偏差估算，居中时最小约 ${min.key_side} mm，防脱边仍搭接约 ${min.retention} mm。未计入偏心、翘曲和喷涂。`);
  }
  for (const contact of fit?.contacts || []) {
    if (contact.separation) {
      const {axis, max_thickness_mm} = contact.separation;
      const names = contact.pair.map(name => ({board:"电路板",base:"底壳",lid:"上盖"})[name] || name);
      rows.push(`公差提示 · ${names.join(" 与 ")} 有 ${contact.solids} 处静态交叠，沿 ${axis} 轴最厚 ${Number(max_thickness_mm.toPrecision(5))} mm。已在副本中验证两者可在小于 ${fit.static_limit_mm} mm 的距离内分开，不阻断装配初筛。`);
    }
    if (!contact.land_projection) continue;
    const projected = contact.land_projection.filter(Boolean);
    const pads = Array.from(new Set(projected.map(p => p.pad)));
    rows.push(`${contact.pair[1]} 与板件的 ${contact.solids} 处交叠中，有 ${projected.length} 处的俯视范围落在顶层焊盘内${pads.length ? "（" + pads.join("、") + "）" : ""}。仍需核对焊接面和实物配合。`);
  }
  if (fit?.vertical_insertions) {
    rows.push(`按电路板和 ${fit.vertical_insertions-1} 个器件的外形范围核对从上方装入的路径。`);
    if (fit.shaft_gauges) rows.push(`已核对 ${fit.shaft_gauges} 处直径 3 mm 的直杆通道，螺帽、长度和公差仍需试装。`);
    for (const [ref, detail] of Object.entries(fit.cable_windows))
      rows.push(`${ref} 直插线包胶让位 ${detail.opening_mm.join(" × ")} mm。插入深度和实际插拔仍需试装。`);
    for (const [a, b, v] of fit.assembly_overlaps)
      rows.push(`装配路径 ${a} 与 ${b} 交叠 ${v} mm³`);
  }
  if (fit?.key_travel_mm) {
    const n = Object.keys(fit.key_travel_mm).length;
    if (n) rows.push(`已核对 ${n} 个键帽的按压空间，实际触发和回弹仍需试装。`);
    for (const [a, b, v] of fit.travel_overlaps)
      rows.push(`${a} 按下时与 ${b} 交叠 ${v} mm³`);
    if (fit.unknown_travel.length) rows.push("缺少行程依据 · " + fit.unknown_travel.join("、"));
    if (fit.height_mismatches.length) rows.push("按键高度与资料不符 · " + fit.height_mismatches.join("、"));
  }
  return electrical + `<section class="payload"><b>实验性功能</b><ul>${serialList(rows)}</ul>
    ${flags.firmware ? firmwareReview(report.results.firmware) : ''}
    ${report.can_recover_case ? '<div class="actions">'+btn("recoverCase", tr("补齐外壳", "Complete enclosure"), "outline")+'</div>' : ""}
    <small>PCB 位于 core/project，附加文件位于 outputs 目录。</small></section>`;
}
function partRatings(library, code) {
  const fields=library?.ratings?.[code];
  if (!fields) return "";
  const classes={"Basic Part":tr("基础库","Basic Part"),"Extended Part":tr("扩展库","Extended Part")};
  return [
    fields["Voltage Rating"] && tr("额定电压 ","Voltage rating ")+fields["Voltage Rating"],
    fields.Tolerance && tr("容差 ","Tolerance ")+fields.Tolerance,
    fields["Temperature Coefficient"] && tr("温度特性 ","Temperature coefficient ")+fields["Temperature Coefficient"],
    classes[fields["JLCPCB Part Class"]] || tr("库分类待核实","Check part class")
  ].filter(Boolean).join(" · ");
}

function showPlacement(review) {
  const [width, height] = review.board_mm;
  const entries = review.materials.flatMap(item => item.refs.map(ref => ({
    ref, item, row:review.placements[ref],
    terms:[ref, item.code, item.maker, item.model, item.value, item.footprint, partRatings(review.library,item.code)].join(" ").toLowerCase()
  })));
  const modes = {surface:tr("表贴","Surface mount"), through:tr("通孔","Through hole"), mixed:tr("混合焊接","Mixed mounting")};
  const dots = entries.map(({ref,row},i) => {
    const [x,y] = row.center_mm;
    return `<circle data-index="${i}" cx="${Number(x)}" cy="${height-y}" r="0.9"><title>${esc(ref)}</title></circle>`;
  }).join("");
  dialog(tr("查找板上元件","Locate a part"),
    `<div class="placement-grid"><div class="part-form">
      <label>${tr("查位号、立创料号、型号或规格","Reference, LCSC number, model or rating")}
        <input id="partSearch" type="search" autocomplete="off" maxlength="100" placeholder="${tr("输入板上的编号或物料信息","Search the board")}">
      </label>
      <label>${tr("匹配的元件","Matching components")}<select id="partMatches"></select></label>
      <div id="partLocation" aria-live="polite"></div></div>
      <div class="placement-board">
        <svg id="placementMap" viewBox="-2 -2 ${width+4} ${height+4}" role="img" aria-label="${tr("电路板顶面元件中心示意","Component centres, top view")}">
        <rect width="${Number(width)}" height="${Number(height)}"/>${dots}<circle id="partPointer" r="2.4" visibility="hidden"/></svg>
        <p>${tr("顶面示意 · 从左下角起算。点圆点或用列表切换位置。","Top view from the lower left. Select a dot or use the list.")}</p>
      </div></div><p class="caution">${tr("预审稿 · 暂勿下单。先核对实物方向、库存和代贴资格。","Review only. Confirm orientation, stock and assembly eligibility before ordering.")}</p>`,
    "placement-dialog");
  const input=$("#partSearch"), picker=$("#partMatches"), details=$("#partLocation"), mark=$("#partPointer");
  function select(index) {
    const found=entries[index];
    if (!found) {
      mark.setAttribute("visibility","hidden");
      details.textContent=tr("没找到匹配的元件。","No matching part.");
      return;
    }
    const {ref, item, row}=found;
    const [x,y]=row.center_mm;
    mark.setAttribute("cx", x);
    mark.setAttribute("cy", height-y);
    mark.removeAttribute("visibility");
    const location=tr(`顶面 · 旋转 ${row.angle}° · 中心 ${x}, ${y} mm`,`Top · ${row.angle}° · centre ${x}, ${y} mm`);
    const usage=tr(`每块板用 ${item.refs.length} 件`,`${item.refs.length} per board`);
    const first=tr("首焊盘","First pad")+" "+row.first+" · "+row.pad_mm.join(", ")+" mm";
    const value=item.value!==item.model ? item.value : "";
    const ratings=partRatings(review.library,item.code);
    const voltage=review.library?.capacitor_voltage;
    const check=voltage?.checked[ref];
    const supply=check ? tr(`${check.net} 标称 ${check.nominal_v} V，由 ${check.source} 供电`,`${check.net}, nominal ${check.nominal_v} V from ${check.source}`)
      : voltage?.unknown.includes(ref) ? tr("两端最大电压待核实","Verify peak voltage across this part") : "";
    details.innerHTML=`<h3>${esc(ref)} · ${esc(item.code)}</h3><p>${esc([item.maker,item.model,value,item.footprint].filter(Boolean).join(" · "))}</p>
      ${ratings ? `<p>${esc(ratings)}${supply ? "<br>"+esc(supply) : ""}</p>` : ""}
      <p>${esc(modes[row.mode])} · ${esc(usage)}<br>${esc(location)}<br>${esc(first)}</p>`;
  }
  function filter() {
    const term=input.value.trim().toLowerCase();
    const indices=entries.map((_,i)=>i).filter(i=>entries[i].terms.includes(term));
    picker.replaceChildren(...indices.map(i => new Option(entries[i].ref+" · "+entries[i].item.code,String(i))));
    picker.disabled=!indices.length;
    const exact=indices.find(i=>entries[i].ref.toLowerCase()===term || entries[i].item.code.toLowerCase()===term);
    if (exact!==undefined) picker.value=String(exact);
    select(picker.value);
  }
  input.oninput=filter;
  picker.onchange=()=>select(picker.value);
  $("#placementMap").onclick=event=>{
    const index=event.target.closest("circle[data-index]")?.dataset.index;
    if (index===undefined) return;
    input.value="";
    filter();
    picker.value=index;
    select(index);
  };
  filter();
  input.focus();
}

function transferReview(t) {
  if (!t) return "";
  const measured = `独立重开后，${Number(t.parts)} 件器件、${Number(t.pads)} 个焊盘逐个与确认的电路相符，包含同号焊盘和未接脚。`;
  if (t.retained) return `<details class="transfer-review"><summary>保留原版布线，未重新导入</summary><p>${measured}</p></details>`;
  if (t.reused_components) return `<details class="transfer-review"><summary>沿用原板 ${Number(t.parts)} 件器件 · 布局前回读 ${Number(t.reads)} 次</summary>
    <p>器件和焊盘保留原来的关联，未重新导入。已核对原理图、原板和新布局的网表，按新版板框重新布线。</p>
    <p>${measured}</p></details>`;
  const time = (Number(t.import_ms) / 1000).toFixed(2);
  const status = t.flag === true ? "返回成功" : t.flag === false ? "返回 false，未确认成功" : "未返回成功标记";
  const note = t.flag === true ? "" : "未重复导入。两次回读均核对了全部器件和每个焊盘的网络。";
  return `<details class="transfer-review"><summary>PCB 导入用时 ${time} 秒 · 布局前回读 ${Number(t.reads)} 次</summary>
    <p>嘉立创 EDA 导入接口${status}。${note}已比对原理图与保存后的 PCB 网表。</p>
    <p>${measured}</p></details>`;
}

function manufacturingReview(d) {
  if (!d.system_review) return "";
  const r = d.preflight;
  if (!r) {
    if (d.system_review.pins?.required_bias?.length) return '<p class="caution">请先处理上电偏置，制造预审已停用。</p>';
    if (!d.can_preflight) return '<p class="caution">布线、图纸或布局还需核对，暂不能导出制造预审资料。</p>';
    return '<div class="actions">' + btn("reviewSystem", tr("预审制造资料", "Review manufacturing files"), "outline") + '</div>';
  }
  if (r.status === "building") return '<p role="status">' + tr(
    "预审中。嘉立创 EDA 忙时会自动排队，空闲后在独立副本上导出并核对物料、贴装坐标、制造层与钻孔。无需重复提交。",
    "Review in progress. If the editor is busy, the job waits automatically. It exports a separate copy and checks the BOM, placement, fabrication layers and drills. No need to resubmit."
  ) + '</p>';
  if (r.status === "incomplete" && ["library", "export"].includes(r.unconfirmed_step)) {
    const detail = r.unconfirmed_step === "library"
      ? tr("导出后复核立创料号、引脚与封装时，未收到嘉立创 EDA 的完整结果。", "The editor did not confirm the part numbers, pins and footprints after export.")
      : tr("嘉立创 EDA 未确认制造资料导出完成。", "The editor did not confirm completion of the manufacturing export.");
    return '<p class="caution" role="alert">' + detail + tr(
      "已保留原工程与中断记录，未发放资料包。请勿重复生成或下单。",
      "The original project and interruption log were kept. No package was issued. Do not regenerate or order."
    ) + '</p>';
  }
  if (r.status === "incomplete" && r.rejected_step)
    return '<p class="caution" role="alert">' + esc(tr(
      `嘉立创 EDA 在“${r.rejected_step}”时拒绝了操作，导出会话已关闭。原生工程和失败记录均已保留，未发放资料包，请勿重复生成或下单。`,
      "The editor rejected a manufacturing export step. The export session closed. The project and error log were retained. No package was issued. Do not regenerate or order."
    )) + '</p>';
  if (r.status === "incomplete" || r.status === "changed")
    return '<p class="caution" role="alert">' + (r.status === "changed" ? "制造资料或预审记录已变化" : "制造预审尚无完整回执") + '。无法沿用检查结果，暂勿下单。</p>';
  const m = r.mounting;
  const guide = r.status==="review" && r.placements
    ? "<p>资料夹中的《采购与安装核对》可按立创料号和位号互查数量、位置与方向。混合器件只计一件，需要确认两种焊接工序。</p>" : "";
  const lines = m ? `<p>物料表与贴装坐标共 ${r.parts} 件，${r.materials.length} 种物料。表贴 ${m.surface.length} 件，通孔 ${m.through.length} 件，混合 ${m.mixed.length} 件。</p>${guide}
    <details><summary>物料与安装方式</summary><ul>${serialList(r.materials.map(item =>
      [item.code, item.maker, item.model + " × " + item.refs.length, item.footprint, partRatings(r.library,item.code), item.refs.join("、")].filter(Boolean).join(" · ")))}</ul>
    <p>通孔 · ${esc(m.through.join("、") || "无")}　混合 · ${esc(m.mixed.join("、") || "无")}</p></details>` : "";
  const drills = r.drills ? `<p>金属化孔 ${r.drills.plated} 个，其中过孔 ${r.drills.via_subset} 个。非金属化孔 ${r.drills.non_plated} 个。</p>` : "";
  const drillWarnings = r.warnings.filter(t => t.includes('G90 header statement found after end of header'));
  const groundStop = r.status === "blocked" && r.unverified_ground_region
    ? '<p class="caution" role="alert">' + esc(tr(
      `未能确认底层第 ${r.unverified_ground_region} 块地铜接回主地铜。制造层检查在这里停止，后续缺少连接记录的项目仍待核实。已保留原图和检查记录。`,
      `The connection from bottom copper region ${r.unverified_ground_region} to the main ground plane could not be verified. Fabrication checks stopped here. Later checks without copper evidence remain unresolved. The design and review records have been kept.`
    )) + '</p>' : "";
  const warnings = r.warnings.filter(t => !drillWarnings.includes(t));
  if (drillWarnings.length) warnings.push(`${drillWarnings.length} 份钻孔文件中的 G90 绝对坐标指令位于文件头结束标记之后。需要制板方确认解析方式。`);
  const range = ([low, high]) => low === high ? String(low) : `${low}–${high}`;
  const footprintRows = [];
  if (r.via_sources) {
    for (const v of r.via_sources.groups) {
      const label = v.footprint ? v.footprint+" 系统库封装" : "板上布线";
      footprintRows.push(label+" · "+v.count+" 个过孔，原生外径 "+(v.outer_mil*.0254).toFixed(4)+" mm，钻孔 "+(v.drill_mil*.0254).toFixed(4)+" mm。");
    }
  }
  const volts=r.library?.capacitor_voltage;
  if (volts) footprintRows.push(`已核对 ${Object.keys(volts.checked).length} 颗电容的额定电压与标称供电。最高输入、瞬态和偏压下的有效容量待核实。库分类不能证明库存或代贴资格。`);
  const paths = r.capacitor_paths;
  if (r.spacing) {
    const category = {line:"异网铜线、过孔及铺铜等", pad_line:"异网焊盘到走线", smd:"表贴焊盘之间", edge:"全部铜图形到普锣板边"};
    for (const [kind, item] of Object.entries(r.spacing.minima)) {
      const layer = item.side === "GTL" ? "顶层" : "底层";
      footprintRows.push(`${category[kind]}最小净距 ${item.gap_mm} mm，限值 ${r.spacing.limits_mm[kind]} mm。${layer}，${item.features.join(" 与 ")}。`);
    }
    footprintRows.push("按双面 1 oz 铜层核对，圆弧采用保守包络。阻焊桥按铜焊盘间距评估，黑、白色至少 0.13 mm，其余常规颜色至少 0.10 mm。" + (r.mask ? "" : "实际阻焊开窗和工厂调整稿待核实。"));
  }
  if (r.mask) {
    const mask = r.mask;
    footprintRows.push(`实际阻焊开窗按导出图形核对，顶面 ${mask.openings.GTS} 个，底面 ${mask.openings.GBS} 个。开窗覆盖焊盘的单边余量下界为 ${mask.coverage_min_mm} mm。开窗外接框最小净距 ${mask.box_gap_mm} mm，不能用它判断成品阻焊桥宽度。工厂调整稿待核实。`);
    const via = mask.via_clearance;
    if (via) {
      const [side,label,num] = via.nearest;
      footprintRows.push(`逐一核对 ${via.count} 个过孔。开窗距孔边净距下界 ${via.minimum_mm} mm，最近处在${side === 'GTS'?'顶面':'底面'} ${label} 与过孔 ${num} 之间。` +
        (via.annulus_review.length ? "可能接触同网焊环的位置已列在《评审说明》。" : ""));
    }
  }
  if (r.ground) {
    const thermal = r.ground.thermal || [];
    footprintRows.push(`底层地铜 ${r.ground.regions} 块。核对 ${r.ground.bridges} 条跨区连接，其中 ${r.ground.direct} 条为底层走线直接连接，` +
      (thermal.length ? `${thermal.length} 条经过金属化焊盘的热焊辐条，` : "") + "其余通过过孔焊环和同网铜线。未验证高频回流。");
    for (const item of thermal) footprintRows.push(`第 ${item.from} 块经 ${item.pad} 两侧热焊辐条接入第 ${item.through} 块，已核对宽 ${item.width_mm} mm 的连续铜带。最小单边余量 ${item.margin_mm} mm。`);
  }
  const edge = r.ground?.edge_entries;
  if (edge) footprintRows.push(`其中 ${edge.count} 处焊环靠近地铜边缘。按实际底层铜盘和钻孔核对，各有宽 ${edge.width_mm} mm 的连续铜带接入地铜，最小单边余量 ${edge.margin_mm} mm。`);
  if (paths?.count) footprintRows.push(`已逐一核对 ${paths.count} 个局部电容的引脚侧和接地侧。其中 ${paths.joined} 条路径通过同网铜线相交或过孔铜环确认，仍有 ${paths.missing.length} 条未确认。未用铺铜推断连通，未验证回流阻抗。`);
  if (r.control_paths?.count) footprintRows.push(`主控与维护信号共 ${r.control_paths.nets} 个网络，检查了 ${r.control_paths.count} 条焊盘间实铜路径，未确认 ${r.control_paths.missing.length} 条。电平与时序待实测。`);
  if (r.reference_paths) footprintRows.push(`核对了 ${r.reference_paths.count} 颗参考电容的标称容量和两端实铜路径，未确认 ${r.reference_paths.missing.length} 颗。实际偏压下的有效容量待测。`);
  if (r.service_contacts) footprintRows.push(`已重开核对维护键相关的 ${r.service_contacts} 个端点。原稿中的空脚说明已更正，复位和下载时序待实测。`);
  if (r.protection_paths) footprintRows.push(`数据保护支路核对了 ${r.protection_paths.count} 条实铜路径，未确认 ${r.protection_paths.missing.length} 条。信号质量和实物保护效果待测。`);
  if (r.library) footprintRows.push(`按 ${r.library.codes.length} 种立创料号重查嘉立创 EDA 专业版系统库，已核对 ${r.library.parts} 件、${r.library.pads} 个焊盘，中心及尺寸最大回读差 ${r.library.max_readback_delta_mm} mm。`);
  if (r.pcb_process) {
    const pcb = r.pcb_process;
    if (pcb.trace_width_mm) footprintRows.push(`按 1 oz 双面板核对，最小线宽 ${pcb.trace_width_mm} mm。`);
    const via = pcb.via_minima_mm;
    if (via?.drill) footprintRows.push(`过孔最小内径 ${via.drill} mm，最小外径 ${via.outer} mm，最小内外径差 ${via.difference} mm。`);
    const gap = r.drills?.npth_copper;
    const tools = r.drills?.tooling;
    if (tools) {
      const registration = tools.via_registration;
      if (registration) footprintRows.push(`按原生工程逐一核对 ${registration.count} 个过孔的顶底铜盘、金属化孔及过孔钻孔文件。单轴坐标和直径最大差 ${registration.max_delta_mm.toFixed(6)} mm，仅反映文件导出精度。`);
      footprintRows.push(`逐孔核对 ${tools.holes} 个孔，全板最小孔边间距 ${tools.gap_mm} mm。`);
      if (tools.component_gap_mm != null) footprintRows.push(`插件孔最小孔边间距 ${tools.component_gap_mm} mm，要求至少 ${tools.limits_mm.component_gap} mm。`);
      if (tools.ring_min_mm.component) footprintRows.push(`双面 1 oz 板插件孔的最小单边焊环 ${tools.ring_min_mm.component} mm。嘉立创极限值 ${tools.limits_mm.component_ring} mm，建议至少 ${tools.limits_mm.preferred_component_ring} mm。`);
      if (tools.plated_slots) footprintRows.push(`有铜槽孔 ${tools.plated_slots} 个，最小槽宽 ${tools.slot_min_mm[0]} mm，最小槽长 ${tools.slot_min_mm[1]} mm。`);
    }
    if (gap) footprintRows.push(`${gap.holes} 个无铜孔，孔边到铜层净距要求至少 ${gap.min_mm} mm。按导出图形保守计算，顶层 ${gap.measured_mm.GTL} mm，底层 ${gap.measured_mm.GBL} mm。`);
    footprintRows.push(`${pcb.process}，外形 ±${pcb.outline_pm_mm} mm，板厚范围 ${range(pcb.thickness_range_mm)} mm，非金属化孔径 ±${pcb.npth_diameter_pm_mm} mm。走线或过孔距板边最小 ${pcb.trace_via_edge_mm} mm，焊盘距板边最小 ${pcb.pad_edge_mm} mm。`);
  }
  for (const [ref, p] of Object.entries(r.connectors || {})) {
    const selected = p.selected;
    if (selected?.locating_count) footprintRows.push(`${ref} 已逐孔核对${selected.locating_source}，共 ${selected.locating_count} 个。孔距 ${p.pitch_mm} mm，距板边 ${range(p.edge_mm)} mm，孔径 ${range(selected.locating_diameters_mm)} mm。`);
    if (p.locating_review || selected?.locating_count) footprintRows.push(`${ref} 原厂建议孔距 ${p.recommended_pitch_mm} mm，距板边 ${p.recommended_edge_mm} mm，孔径 ${p.recommended_diameter_mm} mm。按嘉立创系统库封装复核，仍需试装。`);
    if (selected) footprintRows.push(`${ref} 采用嘉立创系统库 ${selected.code} · ${selected.model}，已核对 ${selected.signal_count} 个信号焊盘。按库封装与板上位置计算，焊盘中心距板边 ${range(selected.signal_depth_mm)} mm，长 ${range(selected.signal_length_mm)} mm，最大回读差 ${selected.max_readback_delta_mm} mm。`);
    if (p.land_pattern_review) (selected ? footprintRows : warnings).push(`${ref} 信号焊盘中心距板边 ${range(p.signal_depth_mm)} mm，原厂建议 ${p.recommended_depth_mm} mm。焊盘长 ${range(p.signal_length_mm)} mm，原厂建议 ${p.recommended_length_mm} mm。`);
  }
  const action = r.status === "review"
    ? '<div class="actions">'+(r.placements ? btn("findPlacement",tr("查找板上元件","Locate a part"),"outline") : "")+btn("preflightFolder", tr("打开预审资料", "Open review files"), "outline")+'</div>'
    : '<p role="alert" class="caution">'+(r.historical ? "旧版预审缺少现行检查" : "未通过或未完成")+' · '+esc(r.failed.join("、"))+'</p>' +
      (d.can_preflight && r.can_update ? '<div class="actions">'+btn("reviewSystem", tr("按现行规则预审", "Review with current rules"), "outline")+'</div>' : '');
  return `<section class="payload" id="manufacturingReview" aria-labelledby="reviewHeading"><b id="reviewHeading">制造预审 · 暂勿下单</b>
    ${transferReview(d.pcb_transfer)}
    ${nativeFormatReview(r.native_format)}
    ${pcbPackage(r.package, r.can_package, d)}
    ${holeReview(r.hole_process)}
    ${smtReview(r.smt_process)}
    ${groundStop}${lines}${drills}${action}${footprintRows.length ? '<details><summary>嘉立创规格、制造工艺与原厂建议差异</summary><ul>'+serialList(footprintRows)+'</ul></details>' : ''}
    ${warnings.length ? '<details open><summary>待核对的制造细节</summary><ul>'+serialList(warnings)+'</ul></details>' : ''}
    ${drillWarnings.length ? '<details><summary>查看钻孔文件原始警告</summary><ul>'+serialList(drillWarnings)+'</ul></details>' : ''}
    <small>未核实实时库存、装配工艺或实物功能。未上传或下单。</small></section>`;
}

function nativeFormatReview(report) {
  if (!report) return "";
  const passed = report.status === "passed";
  const title = report.status === "incomplete"
    ? tr("原生格式校验未完成","Native file check incomplete")
    : passed ? tr("原生格式校验通过","Native file check passed")
    : tr("原生格式校验未通过","Native file check failed");
  const labels = {
    strikeout:tr("原理图文字缺少删除线字段","Schematic text missing strikeout"),
    nc_style:tr("空脚标记缺少显示属性","No-connect markers missing display attributes"),
    footprint_style:tr("封装文字缺少样式属性","Footprint labels missing styles"),
    pad_length:tr("封装焊盘缺少长度字段","Footprint pads missing padLen"),
    board_settings:tr("板图缺少显示或偏好设置","Board display or preference settings missing"),
    via_readback:tr("封装内过孔引用报错，重开时已找到相同位置和网络的图元","Footprint via references flagged despite matching position and net on reopen"),
    other:tr("其他待核实记录","Other unresolved records"),
  };
  const groups = Object.entries(report.groups).map(([k,n])=>labels[k]+" × "+n);
  const display = report.display;
  const history = !display ? "" : display.status === "incomplete"
    ? tr("首次校验未能取得全部明细，已保留原文件。","Initial diagnostics were incomplete. The original files were kept.")
    : display.status === "retained"
    ? tr("文件暂时无法替换，已核实并重开未修改的原稿。","Some files were locked. The unmodified originals were verified and reopened.")
    : display.status === "rejected"
    ? tr("候选文件未通过复核，已保留原文件。","The candidate failed the second check. The original files were kept.")
    : tr(`写入后发现 ${display.before_errors} 个错误。独立重开前补全了 ${display.changed_records} 条记录中的 ${display.fields_added} 个显示字段。保留原始文件，未修改系统库封装。`,
         `LCEDA reported ${display.before_errors} errors after writing. Before reopening, ${display.fields_added} display fields were added to ${display.changed_records} records. Original files were retained. Library footprints were unchanged.`);
  const linked = report.vias.map(v=>v.ref+" · "+v.net+" · PCB1.epcb2 #"+v.line);
  const rows = Object.entries(report.files).map(([file, item]) => {
    const name = file.split("/").pop();
    if (item.failure) return name+" · "+tr("缺少有效回执","No valid result");
    const counts = item.error+tr(" 个错误，"," errors, ")+item.warning+tr(" 个警告"," warnings");
    const examples = item.examples.map(v=>[v.type, v.field || v.code, v.fileLine && "#"+v.fileLine]
      .filter(Boolean).join(" ")).join(" · ");
    return [name, counts, examples].filter(Boolean).join("　");
  });
  return '<details class="native-format'+(passed ? '' : ' caution')+'"><summary>'+
    title+' · '+report.error+tr(" 个错误，"," errors, ")+report.warning+tr(" 个警告"," warnings")+
    '</summary>'+(history ? '<p>'+esc(history)+'</p>' : "")+(groups.length ? '<ul>'+serialList(groups)+'</ul>' : "")+
    (linked.length ? '<details><summary>'+tr("核对封装过孔的网络与报错行","Inspect via nets and record lines")+'</summary><ul>'+serialList(linked)+'</ul></details>' : "")+
    '<p>'+tr("嘉立创 EDA 在原理图、PCB 和拼板源文件中检查字段与引用。下列编号为文件行号，每份文件最多列出五个错误示例。",
      "LCEDA checked fields and references in the schematics, PCB and panel. Up to five example line numbers per file are shown.")+
    '</p><ul>'+serialList(rows)+'</ul><p>'+tr("重开、ERC、DRC 和制造图形的核对结果另列。请保留原始文件和校验报告，未核实前请勿下单。",
      "Reopening, ERC, DRC and manufacturing geometry are checked separately. Keep the originals and reports. Do not order before review.")+'</p></details>';
}

function holeReview(data) {
  if (!data) return "";
  const h = data;
  const questions = h.factory_questions;
  const footprints = Object.entries(questions?.footprint_mask || {})
    .map(([ref, n]) => ref + ' × ' + n).join('、');
  const origins = questions && h.mask_review ? tr(
    '其中布线过孔 ' + questions.routed_mask + ' 个。' +
      (footprints ? '封装内过孔分布为 ' + footprints + '。请按原封装核查，勿自行删孔。' : ''),
    questions.routed_mask + ' of these vias came from routing. ' +
      (footprints ? 'Affected footprints include ' + footprints + '. Check the original footprint before making changes.' : '')
  ) : '';
  const route = h.routing;
  const clearance = route?.minimum.pad_line;
  const copper = route ? tr(
    `已从制板文件核对 ${route.traces} 段走线，最小线宽 ${route.minimum.width.gap_mm} mm。`,
    `Checked ${route.traces} traces against Gerber. Minimum width ${route.minimum.width.gap_mm} mm.`
  ) + (clearance ? tr(
    `焊盘到异网走线最小净距 ${clearance.gap_mm} mm，要求至少 ${route.limits_mm.pad_line} mm。详见《先读我》中的走线坐标。`,
    ` Minimum pad-to-unrelated-trace gap ${clearance.gap_mm} mm. Required minimum ${route.limits_mm.pad_line} mm. See trace coordinates in 先读我.html.`
  ) : "") : "";
  const sizes = h.diameters.map(([d,n]) => d+" mm × "+n).join("  /  ");
  const issues = [
    route?.review.length && tr(
      "线宽或铜间距低于通用要求，请先与嘉立创核对极限工艺。",
      "Confirm widths or gaps below general guidance with JLC."),
    route?.black_white_review && tr(
      "选黑色或白色阻焊时须复核阻焊桥。",
      "Confirm the solder mask bridge for black or white masks."),
    h.edge_review && tr(
      "铜到板边的最小净距低于普锣通用制造要求，请确认锣边方案。",
      "Confirm routing with JLC. The minimum copper clearance is below the general routing guidance."),
    h.tool_review && tr(
      `${h.tool_review} 个金属化槽窄于钻孔指引所列的最小钻刀。请确认实际刀具。`,
      `Confirm tooling for ${h.tool_review} plated slots narrower than the drill guide's minimum bit.`),
    h.mask_review && tr(
      `${h.mask_review} 个过孔的铜环可能碰到阻焊开窗，先核对双面盖油范围。`,
      `Check both masks for ${h.mask_review} via rings that may touch an opening. `) + origins,
    h.check_nonstandard && tr(
      `${h.check_nonstandard} 个过孔低于通用制造要求。请确认非常规孔径和塞孔方案。`,
      `Confirm the process for ${h.check_nonstandard} vias below the general guide dimensions.`),
    h.via_gap_review && tr("过孔间距低于通用制造要求，需厂方确认。","Confirm via spacing below the general guide with JLC."),
    h.below_optimum && tr(
      `${h.below_optimum} 个槽孔短于槽宽的 2.5 倍，其中 ${h.below_double} 个短于 2 倍。请核对钻槽偏斜和插脚配合。`,
      `${h.below_optimum} slots are shorter than 2.5 times their width, including ${h.below_double} below twice their width. Confirm machining and pin fit.`),
    h.ring_review && (questions ? tr(
      `槽孔 ${questions.slot_pins.join('、')} 的最小单边焊环为 ${questions.slot_min_ring_mm} mm，低于槽孔指引的 ${questions.slot_limit_mm} mm 极限。请嘉立创确认焊环和表面处理，不能按装配公差忽略。`,
      `The smallest annular ring on slots ${questions.slot_pins.join(', ')} measures ${questions.slot_min_ring_mm} mm, below the slot guide limit of ${questions.slot_limit_mm} mm. Ask JLC to confirm the ring and finish. Assembly tolerances do not apply.`
    ) : tr(
      `${h.ring_review} 个槽孔的单边焊环低于槽孔指引的 0.2 mm 极限。请先向嘉立创确认焊环和表面处理。`,
      `Rings on ${h.ring_review} slots fall below the slot guide’s 0.2 mm limit. Confirm the ring and finish with JLC.`)),
  ].filter(Boolean);
  const title = tr(`过孔与槽孔 · ${h.via_count} 个过孔，${h.slots} 个金属化槽`,
                   `Drill review · ${h.via_count} vias and ${h.slots} plated slots`);
  return '<details class="hole-review'+(issues.length ? ' caution' : '')+'"><summary>'+esc(title)+'</summary>'+
    (copper ? '<p>'+esc(copper)+'</p>' : '')+
    (sizes ? '<p>'+esc(tr("钻孔表","Drill table")+" · "+sizes)+'</p>' : '')+
    (h.ink_included === false ? '<p>'+esc(tr(
      `双面板常规过孔盖油，孔内不塞油。铜到板边最小净距 ${h.edge_mm} mm。`,
      `Standard two-layer orders cover vias with solder mask without filling them. Minimum copper-to-edge clearance is ${h.edge_mm} mm.`))+'</p>'+
      (h.via_count ? '<p>'+esc(tr(
        `按塞油要求核对 0.35 mm 间距，有 ${h.land_gap_review} 个过孔的铜环、${h.bore_gap_review} 个过孔的孔边靠近开窗焊盘。两项有重叠，详见逐孔表。`,
        `For the 0.35 mm fill check, ${h.land_gap_review} via rings and ${h.bore_gap_review} bores are close to exposed lands. The counts overlap. See the drill table.`))+'</p>' : '') : '')+
    (issues.length ? '<ul>'+serialList(issues)+'</ul>' : '')+
    '<p>'+esc(tr("打开资料包中的《先读我》和《钻孔定位.svg》，按位置核对。厂方尚未确认塞孔、表面处理或生产稿。",
      "See 先读我.html and 钻孔定位.svg inside the package. Via filling, finish and production artwork still require factory review."))+'</p></details>';
}

function smtReview(data) {
  if (!data) return "";
  const rule = data.panel_features;
  const sides = {T:tr("顶面","top"),B:tr("底面","bottom")};
  const edges = {left:tr("左","left"),right:tr("右","right"),top:tr("上","top"),bottom:tr("下","bottom")};
  const locations = Object.entries(data.near_edge_mm).map(([ref,gaps]) =>
    ref+" · "+Object.entries(gaps).map(([edge,gap]) => edges[edge]+" "+gap+" mm").join(" / "));
  const flags = {
    size:tr("单板尺寸超出范围","Single board outside size range"),
    confirm_length:tr("经济型长边上限在两份官方资料中不同，须询厂","Confirm the differing long-edge limits with JLC"),
    thickness:tr("板厚不适用","Unsupported thickness"),
    two_sides:tr("两面都有表贴焊盘","Surface pads on both faces"),
    panel_required:tr("单板偏小，须核实拼板后的加工尺寸","Check the panel size for this small board"),
    confirm_boundary:tr("单板处于尺寸下限，须确认加工尺寸","Confirm the lower size boundary"),
    precision:tr("须核对低于产线精度下限的物料","Confirm parts below line limits"),
  };
  function service(key, name, note) {
    const limits = data.limits?.[key], row = data[key];
    const issues = row.issues.map(issue => flags[issue]).concat(row.precision_review || []);
    const warn = issues.length ? '<p class="caution">'+esc(issues.join(" · "))+'</p>' : "";
    const limitsText = limits ? tr("片式元件最小 ","Smallest chip ") + limits.chip +
      tr("，IC 脚距至少 ",", IC pitch ≥ ")+limits.ic_mm+tr(" mm，BGA 球距至少 "," mm, BGA pitch ≥ ")+limits.bga_mm+" mm" : "";
    return '<p><b>'+name+'</b>　'+esc(note)+'</p>'+warn+(limitsText ? '<p>'+esc(limitsText)+'</p>' : "");
  }
  const economy = service("economy",tr("经济型","Economy"),
    tr("只焊一面，可用单板或邮票孔拼板，无需用户加工艺边和光点。","One side only. Single boards or tab-routed panels. No customer rails or fiducials required.") +
    (data.reflow ? tr("固定回流温度范围 "," Fixed reflow range ")+data.reflow.economy_c.join("–")+" ℃" : ""));
  const standard = service("standard",tr("标准型","Standard"),
    tr("支持单面或双面。须确认工艺边和光点，常规工艺边宽 ","One or both sides. Rails and fiducials required. Typical rail width ") +
    rule.rail_mm+tr(" mm，光点中心到生产板外边至少 "," mm. Fiducial centre to panel edge ≥ ")+rule.fiducial_to_edge_mm+" mm");
  const pending = Object.values(data.precision || {}).filter(item => !item.below).flatMap(item => item.refs);
  const fit = data.panel_reference_mm ? '<p>'+tr("按板厚建议的拼板尺寸　","Suggested panel size for this thickness　")+
    esc(data.panel_reference_mm.join(" × "))+' mm</p>' : "";
  return '<details class="smt-review"><summary>'+tr("嘉立创贴片工艺","JLC domestic assembly")+
    ' · '+tr("待厂方确认","Pending factory review")+'</summary><p>'+
    tr("本包是普锣单板，不含生产拼板。表贴焊盘所在面　","Routed single board. No panel supplied. Surface pads on　")+
    esc(data.smd_faces.map(k=>sides[k]).join(" / ") || tr("无","none"))+'</p>'+economy+standard+fit+
    (locations.length ? '<p>'+tr("焊盘距成品板边不足 ","Pad clearance below ")+esc(rule.rail_mm)+' mm</p><ul>'+serialList(locations)+'</ul>' : "")+
    (pending.length ? '<p>'+tr("待核封装和贴片精度　","Package and precision to check　")+esc(pending.join(", "))+'</p>' : "")+
    '<p>'+tr("焊盘余量不能证明器件本体能通过导轨。请核对板外伸出空间、湿敏等级、回流兼容性和厂方生产稿。","Pad clearance does not prove body clearance. Check overhangs, moisture ratings, reflow limits and the factory artwork.")+'</p></details>';
}

function pcbPackage(pack, canPackage, d) {
  if (canPackage) return '<div class="pcb-package"><b>' +
    tr(pack ? "PCB 资料包不完整或已变化" : "PCB 资料尚未打包",
       pack ? "PCB package missing or changed" : "PCB package pending") +
    '</b><p>' + tr("可以从原工程和预审文件重新核对并打包。保留旧文件，不调用模型或重新绘图。",
    "Recheck the original project and reviewed files locally. Existing files are kept. No model call or redraw.") +
    '</p><div class="actions">' + btn("rebuildPcb", tr("核对并打包已有资料", "Package reviewed files"), "primary") + '</div></div>';
  if (!pack) return "";
  if (pack.status !== "verified") return '<p class="caution" role="alert">'+esc(
    pack.issues?.join("。") || "资料包不完整或校验结果已变化，不能沿用。原工程和预审文件单独核对。"
  )+'</p>';
  const edition = packageEdition(pack);
  return `<div class="pcb-package"><b>PCB 设计资料已核对</b>
    <p>解压后打开《先读我》。包内有可编辑的嘉立创工程、原理图、PCB、物料表、贴装坐标和制板文件。请勿把整包交给板厂。</p>
    ${edition >= 4 ? "<p>请在《先读我》中核对按键预留和板厚。已核实的接口会标出插入方向。</p>" : ""}
    ${edition >= 6 ? "<p>打开《逐脚对照》，可以从按键或接口查到原理图、焊盘和走线。" + (edition >= 8 ? "可切换顶底层走线和地铜，查看安装孔。" : "") + "</p>" : ""}
    ${edition >= 17 ? "<p>在《逐脚对照》的「用料」中输入计划板数，按立创料号查看总用量。单板用料包含全部器件，表贴候选另附同位号的坐标表。请单独核实通孔和混合封装的焊接方式。</p>" : ""}
    ${edition >= 18 ? "<p>选中位号，蓝色十字标出元件中心，黄色圆环标出参考焊盘。请用厂方贴片图核实方向与极性。</p>" : ""}
    ${edition >= 7 ? "<p>已对照原生板、重开读数、安装孔和底层地铜制造图。回流、温升和实物配合仍需核实。</p>" : ""}
    ${edition >= 9 ? "<p>已逐一核对两面焊盘、阻焊开窗和锡膏图形。《先读我》列出了封装自定义开口及通孔处的锡膏图形，仍须确认工厂钢网和焊接工艺。</p>" : ""}
    ${edition >= 16 ? "<p>已从顶层丝印制板文件逐笔核对位号、维护键文字及其与开窗的距离。在逐脚对照中选择器件，可查看对应的印字与焊盘。</p>" : ""}
    ${d?.pcb_revision ? '<p>改板要求　'+esc(d.pcb_revision.text)+'</p><p>已与原版核对物料、封装、焊盘和逐脚接线。'+(d.study?.layout_checks?.original_sheets?.only_dielectric_changed ? '原生板文件仅改变了介质厚度，沿用原版走线、过孔和地铜。' : '')+'原版中的尺寸说明仅供追溯。</p>' : ""}
    <div class="actions">${btn("pcbPackage",tr("打开 PCB 资料包目录","Open PCB package folder"),"primary")}
    ${d?.can_revise_pcb ? btn("revisePcb",tr("修改板子尺寸","Change board dimensions"),"outline") : ""}
    ${d?.pcb_revision ? btn("comparePcb",tr("和上一版对照","Compare with previous board"),"outline") : ""}</div>
    <details><summary>核验文件版本 · ${pack.files} 个文件</summary><small>${esc(pack.filename)}<br>SHA-256　${esc(pack.sha256)}</small>
    <p>将 ZIP 交给其他人时，请通过可信渠道单独提供上面的核验码或同目录的 receipt.json。对方可在「首板核对」中核验文件。</p>
    ${btn("receivePcb",tr("核对收到的 PCB 资料包","Verify PCB packages"),"outline")}</details></div>`;
}

function revisePcb() {
  if (busy || !draft?.can_revise_pcb) return;
  const target = draft;
  if (words.value.trim()) return notice("请先发送或清空对话框里的内容，避免漏掉条件。");
  const current = target.study.board_mm.join(" × ")+" mm，板厚 "+target.preflight.pcb_process.nominal_mm+" mm";
  dialog(tr("修改板子尺寸","Change board dimensions"),
    '<form id="revisionForm" class="part-form"><p>原板为 '+esc(current)+'。只写想改的尺寸，没提到的尺寸沿用原值。</p>'+
    '<label for="revisionWords">想把板子做多大？</label><input id="revisionWords" maxlength="240" required placeholder="例如，把板宽改成 100 毫米，板厚改为 1.2 毫米">'+
    '<p>板厚支持 1.0、1.2、1.6 毫米。新版本保留物料、接线和动作。只改板厚会保留原有布局和布线，改板宽或板高会重新布局布线。预览不调用模型，不绘图。</p>'+
    '<p id="revisionStatus" role="status"></p><button class="primary" type="submit">核对新尺寸</button></form>', "pad-confirm");
  const field = $("#revisionWords"), status = $("#revisionStatus");
  field.focus();
  $("#revisionForm").onsubmit = async e => {
    e.preventDefault();
    if (busy || draft !== target || !modal.open) return;
    const submit = $("#revisionForm button");
    lock(true); field.readOnly = submit.disabled = true;
    status.textContent = "正在核对原版、物料、接线和新板框…";
    try {
      const next = await call("prepare_pcb_revision",{name:target.id,expected_version:target.version,words:field.value.trim()});
      if (!modal.open || draft !== target || !field.isConnected) return;
      modal.close();
      showStudy(next,target.id,false);
    } catch (error) {
      status.textContent = error.message;
      field.focus();
    } finally {
      field.readOnly = submit.disabled = false;
      lock(false);
    }
  };
}

function showEditCopy(target, copy) {
  if (copy.status !== "copied" || copy.checked_after_edits !== false || copy.order_ready !== false)
    throw Error(tr("未取得完整的副本记录。","Incomplete copy record."));
  target.innerHTML = `<p><strong>${tr("嘉立创 EDA 编辑副本已创建","LCEDA working copy created")}</strong></p>
    <p>${tr("请用专业版打开副本里的","Open in LCEDA Pro")} <code>${esc(copy.entry.split("/").pop())}</code></p>
    <p>${Number(copy.pages)} ${tr("页原理图和 PCB 已核对，共","schematic pages and the PCB checked in")} ${Number(copy.files)} ${tr("份原生文件。移动工程时请复制整个 project 文件夹。","native files. Move the whole project folder together.")}</p>
    <p><code>runs/pcb-edits/${esc(copy.id)}/project</code></p>
    <p class="caution">${tr("原件和回执保留。手动修改后请重新检查，新改动不在原版验收范围内。","The original and its receipt are preserved. Recheck any changes you make.")}</p>
    <div class="actions"><button type="button" class="primary open-edit">${tr("打开副本目录","Open copy folder")}</button></div>`;
  target.querySelector(".open-edit").onclick = async () => {
    try { await call("pcb_edit_folder", {folder:copy.id}); }
    catch (error) { target.append(document.createTextNode(error.message)); }
  };
}

async function copyPcbProject() {
  const pack = draft?.preflight?.package;
  if (busy || !draft?.study || !packageEdition(pack)) return;
  const origin = draft;
  lock(true);
  try {
    const copy = await call("copy_pcb_project", {name:origin.id,expected_version:origin.version,sha256:pack.sha256});
    if (origin !== draft || copy.sha256 !== pack.sha256 || copy.version !== origin.version)
      throw Error(tr("当前工程已变化，请检查编辑副本目录。","The project changed. Check the working copies folder."));
    dialog(tr("编辑副本","Working copy"), '<div id="editCopyResult" class="part-form"></div>', "pad-confirm");
    showEditCopy($("#editCopyResult"), copy);
  } catch (error) {
    notice(error.message);
  } finally {
    lock(false);
  }
}

async function comparePcb() {
  if (busy || !draft?.pcb_revision) return;
  lock(true);
  try {
    const r = await call("compare_pcb_revision", {name:draft.id,expected_version:draft.version});
    const sheets = r.schematics_identical && r.panel_identical ? "原理图和拼板文件未变。" : "原理图或拼板文件有变化，请查看对照。";
    const silk = r.lettering == null ? "旧版资料不足以比较丝印。" : "顶层文字有 "+r.lettering+" 处变化。";
    notice("对照已保存。"+sheets+r.placements+" 个位号摆放变化，"+r.routing+" 组端点的走线或过孔有变化，"+
      r.mounts+" 个安装孔有变化。底层地铜记录"+(r.ground_identical?"未变。":"有变化。")+silk);
  } catch (error) {
    notice(error.message);
  } finally {
    lock(false);
  }
}

function pourReview(study) {
  const review = study.layout_checks?.ground?.refinement;
  if (!review) return "";
  const sites = review.sites_mm.length;
  const rows = (review.inside_pads || []).map(t =>
    t.pad + " · " + t.net + " · 原生线长 " + t.length_mm + " mm，整段距焊盘边界至少 " + t.margin_mm + " mm");
  const note = review.remaining ? '<p class="caution">底层地铜仍有 '+review.remaining+' 段短弧，导出时可能变成直线。请查看制造预审结果。</p>' : "";
  if (!sites) return note;
  return '<details><summary>底层地铜局部修订 · '+sites+' 处</summary><p>为避免短弧在导出时变成直线，在原铺铜空隙边缘设置了局部禁覆铜区。填充轮廓面积减少 '+Number(review.area_loss_mm2)+' mm²。原生走线和过孔未变化，实际回流仍需检查。</p>' +
    (rows.length ? '<p>以下短线存在于原生文件中，重开时编辑器未单列。已核对整段位于同网焊盘内部。</p><ul>'+serialList(rows)+'</ul>' : '') +
    '</details>' + note;
}

function recoverCase() {
  if (busy || !draft?.system_review?.can_recover_case) return;
  const target = draft;
  const check = target.system_review.requested.case_check;
  dialog(tr("补齐外壳", "Complete enclosure"),
    '<div class="part-form"><p>将从嘉立创 EDA 工程副本重新导出板件，优先使用已核对的本机三维模型。缺失时仅下载指定的公开原厂模型。</p>' +
    (check ? '<p>按原设置运行 FreeCAD 装配检查。</p>' : '') +
    '<p>不会重新绘图、调用对话模型或编译固件。原始记录保留。</p>' +
    btn("confirmCase", tr("开始补齐", "Continue"), "primary") + btn("close", tr("返回", "Back"), "outline") + '</div>', "pad-confirm");
  $("#modal [data-act=confirmCase]").onclick = async () => {
    if (busy || !modal.open || target !== draft || !target.system_review.can_recover_case) return;
    modal.close();
    lock(true);
    const params = {name:target.id, expected_version:target.version};
    const display = data => {
      if (target === draft && data?.system_review) target.system_review = data.system_review;
    };
    try {
      notice("正在单独补齐外壳，请等待工程副本完成核对。");
      display(await call("recover_case", params));
    } catch (error) {
      try { display(await call("result", params)); } catch { /* never repeat the export */ }
      if (target.system_review.case_recovery !== "verified") notice(error.message);
    } finally {
      lock(false);
      if (target === draft) showCanvas();
    }
  };
}

async function rebuildPcb() {
  if (busy || !draft?.preflight?.can_package) return;
  const target = draft;
  const params = {name: target.id, expected_version: target.version};
  lock(true);
  try {
    target.preflight = await call("rebuild_pcb_package", params);
  } catch (error) {
    try {
      target.preflight = (await call("result", params)).preflight;
    } catch { target.preflight = {status:"changed"}; }
    if (target.preflight?.package?.status !== "verified") notice(error.message);
  } finally {
    lock(false);
    if (target === draft) {
      showCanvas();
      $("#manufacturingReview")?.scrollIntoView({block:"nearest"});
    }
  }
}

function reviewSystem() {
  if (busy || !draft?.can_preflight || (draft.preflight && !draft.preflight.can_update)) return;
  const target = draft;
  dialog(tr("预审制造资料", "Review manufacturing files"),
    '<div class="part-form"><p>' + tr(
      "嘉立创 EDA 忙时会自动排队，最长等待 8 分钟。将打开独立副本，按立创料号重查封装，导出 BOM、贴装坐标和 Gerber，与重开的工程逐项核对。通过后在本机打包。",
      "The review queues for up to 8 minutes. It opens a separate copy, checks footprints by LCSC number and compares the BOM, placement and Gerber files with the reopened project before packaging them locally."
    ) + '</p><p>' + tr(
      "原工程保持不变。不会调用模型、重新绘图、生成外壳或固件，也不会上传或下单。",
      "The original project stays unchanged. No model calls, redraws, enclosure or firmware generation, uploads or orders."
    ) + '</p>' +
    btn("confirmPreflight", tr("开始预审", "Start review"), "primary") + btn("close", tr("返回", "Back"), "outline") + '</div>', "pad-confirm");
  $("#modal [data-act=confirmPreflight]").onclick = async () => {
    if (busy || !modal.open || target !== draft || (target.preflight && !target.preflight.can_update)) return;
    modal.close();
    lock(true);
    target.preflight = {status:"building"};
    showCanvas();
    const params = {name: target.id, expected_version: target.version};
    try {
      target.preflight = await call("preflight_system", params);
    } catch (error) {
      // Read the receipt only. Never resubmit an export after a lost response.
      target.preflight = {status:"incomplete"};
      try {
        const reopened = await call("result", params);
        if (reopened.preflight) target.preflight = reopened.preflight;
      } catch { /* keep the incomplete warning */ }
      if (target.preflight.status !== "review") notice(error.message);
    } finally {
      lock(false);
      if (target === draft) {
        showCanvas();
        $("#manufacturingReview")?.scrollIntoView({block:"nearest"});
      }
    }
  };
}

function routeReview(s) {
  const runs = s.layout_checks?.route_attempts;
  if (!runs || runs.length !== 2) return '';
  const [first, second] = runs;
  const stop = first.recovery === 'buffer_allocation' ?
    '嘉立创 EDA 报告内存分配失败。' : '嘉立创 EDA 已确认取消首轮布线。';
  const note = s.routing_complete ? '换向后，重开工程未发现飞线或 DRC 违规。' :
    '换向后仍未通过全部布线检查，保留当前工程供核对。';
  return '<details><summary>已自动调整布线方向</summary><p>首轮用时 ' + Math.round(first.elapsedMs / 1000) +
    ' 秒。' + stop + '系统核对器件、禁布区和原有铜层图形未变后，自动换向布线，用时 ' +
    Math.round(second.elapsedMs / 1000) + ' 秒。' + note + '</p></details>';
}

function routeWarningText(s) {
  const runs = s.layout_checks?.route_attempts;
  const last = runs?.at(-1);
  const timedOut = run => run.cancelRequested === true && run.partial === false &&
    ['canceled', 'cancelled'].includes(run.state);
  let reason = '布线或独立检查未通过。';
  if (last && timedOut(last)) {
    reason = runs.length === 2 && runs.every(timedOut) ?
      '两个方向的自动布线均超时，嘉立创 EDA 已确认取消。' :
      '自动布线超时，嘉立创 EDA 已确认取消本轮布线。';
  } else if (last?.state === 'completed' && last.partial === false) {
    reason = '嘉立创 EDA 已结束布线，但重开工程后未通过检查。';
  }
  const nets = s.unrouted_nets?.length ? '（' + s.unrouted_nets.join('、') + '）' : '';
  const open = s.ratlines ? '还剩 ' + Number(s.ratlines) + ' 条飞线' + nets + '。' : '';
  const count = Number(s.violations?.['No Connection']);
  const detail = count > 0 && count <= s.drc ? '，其中 ' + count + ' 项未连接' : '';
  return reason + open + 'DRC ' + s.drc_state + ' / ' + Number(s.drc) + detail +
    '。已保留可编辑工程，未生成制造预审包，请勿打样。';
}

function boardOverview(d) {
  const s = d.study, pack = d.preflight?.package;
  const edition = packageEdition(pack);
  if (!edition || d.preflight.status !== "review" || !s.routing_complete ||
      s.drc_state !== "passed" || s.drc || s.ratlines || s.sheet_errors || d.layout_check?.passed === false)
    return "";
  const pins = d.system_review?.pins;
  return `<section class="board-overview" aria-label="PCB 检查摘要">
    <p><strong>嘉立创 EDA 已独立重开</strong>　${Number(s.parts)} 件器件 · ${Number(s.pads)} 个焊盘 · ${d.pages.length} 页原理图</p>
    ${d.read_recovered ? '<p>首次读取中断，已保留记录。确认原件未变后，独立重读通过，未重新绘图。</p>' : ''}
    <p>图纸错误 ${Number(s.sheet_errors)} · DRC ${Number(s.drc)} · 飞线 ${Number(s.ratlines)}${pins ? " · 已核对 "+Number(pins.float_count)+" 个浮脚" : ""}</p>
    <p class="board-boundary">评审稿，暂勿下单或上电。仍有 ${d.preflight.warnings.length} 条制造提示，实物功能待测。</p>
    <div class="actions">
    ${edition >= 6 ? btn("pcbExplorer",tr("打开逐脚对照","Explore PCB connections"),"primary") : ""}
    ${btn("studyDetails",tr("查看资料包与制造提示","Package and review notes"),"outline")}
    </div></section>`;
}

function poseText(at) {
  return "(" + at.slice(0,2).map(Number).join(", ") + " mm) " + Number(at[2]) + "°";
}
function editSummary(edit, moves) {
  const item = row => esc(row.ref) + " · " + poseText(row.before) + " → " + poseText(row.after);
  const rows = [];
  if (edit) {
    rows.push(...edit.positions.map(item));
    if (edit.before_layers !== edit.after_layers) rows.push(`PCB · ${Number(edit.before_layers)} 层 → ${Number(edit.after_layers)} 层`);
  }
  if (moves) rows.push(...moves.map(row=>"接管调整 · "+item(row)));
  return rows.length ? '<section class="edit-report"><h3>摆位与层数变更</h3><ul><li>'+rows.join('</li><li>')+'</li></ul></section>' : "";
}
function testProject(d) {
  return !!(d?.test_only || d?.study?.test_only || d?.audit?.test_only);
}
function testNotice(d) {
  return testProject(d) ? '<p class="caution" role="alert"><strong>测试工程</strong>。未经实物验证，不得用于生产，不作为后续工作的可靠来源。</p>' : '';
}
function studyCanvas(d) {
  const s = d.study;
  const info = s.type === 'placement' ? '仅封装摆位' : (s.layers ? s.layers+' 层 · ' : '') + s.traces+' 段走线 · '+s.vias+' 个过孔 · '+s.ratlines+' 条飞线';
  const routeWarning = s.routing_complete === false ?
    '<p class="caution" role="alert">' + esc(routeWarningText(s)) + '</p>' : '';
  const recommendation = s.layer_choice ? '<p>'+ (s.layer_choice.source === 'model' ? '模型建议' : '按需求指定') + ' · ' + Number(s.layers) + ' 层，' + esc(s.layer_choice.reason) + '</p>' : '';
  const warning = testNotice(d) + recommendation + editSummary(s.edit, s.manual_moves) + routeWarning + routeReview(s) + outputReview(d.system_review) + (d.layout_check ? `<p role="status"><strong>${d.layout_check.passed ? "布局核对" : "布局未通过 · 暂勿打样"}</strong> · ${esc(d.layout_check.message)}</p>` : "") + pourReview(s) + manufacturingReview(d);
  const issues = routeWarning || d.layout_check?.passed === false || s.drc || s.erc || s.sheet_errors || s.ratlines || s.drc_state !== 'passed';
  const overview = boardOverview(d);
  if (s.type === 'graph' && (plainDesign() || overview)) {
    const problems = routeWarning || s.ratlines || s.drc || s.sheet_errors || s.drc_state !== 'passed';
    const outcome = testProject(d) ? '测试工程已保存，仅用于本次软件检查。' : d.layout_check?.passed === false ? '此版本仅供查看，请先修正布局。' : problems ? '还需检查部分连接，暂时不要下单。' : '已保存可编辑的电路板和原理图。' + (s.erc ? '部分连接还需要复核，打样前请先检查。' : '');
    const pages = btn('studyPage','电路板','outline',0)+d.pages.map((_,i)=>btn('studyPage','原理图 '+(i+1),'outline',i+1)).join('');
    return `<div class="report idea native-view" id="idea">
      <div class="folio">${ic('board')} 嘉立创 EDA / ${s.board_mm.join(' × ')} mm</div>
      <h2>${plainDesign() ? "电路板初版" : esc(s.title)}</h2>
      ${overview || "<p>"+outcome+"</p>"+warning}
      <div class="actions sheet-tabs">${pages}</div>
      <div class="native-preview"><img alt="嘉立创 EDA 中的 PCB" id="studyPreview" src="${d.layout}"></div>
      ${overview ? warning : ""}
      ${d.usage ? '<p>'+esc(d.usage)+'</p>' : ''}
      <details class="engineering"${!plainDesign() && issues ? " open" : ""}><summary>查看设计和检查记录</summary><p>${info} · DRC ${esc(s.drc_state)} / ${s.drc} · ERC ${s.erc} · 图框 ${s.sheet_errors}</p><p>${esc((d.open_pins||[]).join('、'))}</p><ul>${serialList(s.notes)}</ul><p>${esc(Object.entries(s.violations).map(([k,v])=>k+' × '+v).join(' · '))}</p></details></div>`;
  }
  const checks = s.notes.filter(x=>x.includes('按高阻负载估算'));
  const summary = (checks.length ? '<p>'+checks.map(esc).join('<br>')+'</p>' : '') +
    (d.open_pins?.length ? '<p>图中未接的引脚：'+esc(d.open_pins.join('、'))+'。以实际网络为准。</p>' : '');
  return '<div class="report idea native-view" id="idea"><div class="folio">'+ic('board')+' 嘉立创 EDA / '+s.board_mm.join(' × ')+' mm</div><h2>'+esc(s.title)+'</h2><p>'+s.parts+' 件器件 · '+info+'</p>'+warning+'<div class="actions">'+btn('studyPage','PCB','outline',0)+d.pages.map((_,i)=>btn('studyPage','原理图 '+(i+1),'outline',i+1)).join('')+'</div><div class="native-preview"><img alt="原生工程预览" id="studyPreview" src="'+d.layout+'"></div>'+summary+'<p>'+esc(s.notes.at(-1))+'</p><details class="engineering"'+(issues?' open':'')+'><summary>工程核对 · DRC '+(s.drc_state==='passed'?s.drc:esc(s.drc_state)+' / '+s.drc)+' · ERC '+s.erc+' · 图框问题 '+s.sheet_errors+'</summary><p>'+esc(s.notes.slice(0,-1).filter(x=>!checks.includes(x)).join(' '))+'</p><p>'+esc(Object.entries(s.violations).map(([k,v])=>k+' × '+v).join(' · '))+'</p></details></div>';
}
function canDesign(d) {
  return !!(d?.architecture && !requiresLayout(d) && !d.alignment?.blocked && !d.parts?.path && !d.io_trial && !d.measurement && !d.wiring && !d.active_sheet && env.eda && selected && !current());
}
async function designFromWords() {
  const text = draft?.intake || draft?.brief ? draft.text : turns.at(-1)?.partial?.description;
  if (busy || base || !text || !env.eda || !selected) return;
  const typed = words.value.replace(/[\r\n]+/g, ' ').trim();
  if (typed && (draft?.intake || draft?.brief || typed !== text)) return notice('请先发送或清空输入框内的新条件。');
  lock(true);
  try {
    const recovered = await call('outline_from_words', {text});
    draft = recovered;
    words.value = '';
    sessionStorage.setItem('version','new');
    turns.push({reply:'<p>我会按你的原话和补充重新设计，先前的候选与接线保持原样。</p>'});
    renderFrame();showCanvas();renderChat();
  } catch(e) { notice(e.message); return; } finally {lock(false);}
  if (readyStudy(draft)?.type === 'bridge') return prepareStudy();
  if (canDesign(draft)) return designFromOutline();
}
async function designFromOutline() {
  if (busy || !canDesign(draft)) return;
  if (words.value.trim()) return notice('请先发送或清空输入框里的新条件。');
  const source = draft.save_key || draft.id;
  lock(true);
  delete draft.designIssue;
  $('#next').textContent = '正在查库、核对接线并自动修正不合适的组合…';
  try {
    const {proposal,design_note,...result} = await call('plan_design',{source,provider:selected});
    if (source !== (draft?.save_key || draft?.id)) return;
    draft = {...draft,...result,assisted:true};
    delete draft.ticket;
    delete draft.auto_draw;
    delete draft.auto_study;
    delete draft.design_note;
    if (result.save_key) {delete draft.id; sessionStorage.setItem('version','new');}
    if (proposal) showStudy(proposal, draft.save_key, false);
    else if (!result.system_design) designProblem(design_note);
  } catch(e){designProblem(e.message);} finally {lock(false);renderFrame();showCanvas();renderChat();}
}
async function prepareSystem() {
  const source = draft?.save_key;
  if (busy || !source || !draft.system_design?.devices) return;
  if (words.value.trim()) return notice("请先发送或清空输入框里的新条件。");
  lock(true);
  $("#next").textContent = "正在复核器件、接线和供电，尚未绘图…";
  try {
    const proposal = await call("prepare_system", { source });
    if (source === draft?.save_key) showStudy(proposal, source, false);
  } catch (e) {
    notice(e.message);
  } finally {
    lock(false);
    renderChat();
  }
}
async function prepareStudy(useModel = false, controls = false) {
  if (busy || !readyStudy(draft)) return;
  if (words.value.trim()) return notice('请先发送或清空输入框里的新条件。');
  const source = draft.save_key || draft.id;
  lock(true);
  try {
    if (controls) $('#next').textContent = '正在重新查库，按实际脚号核对输入电路，尚未绘图…';
    if (useModel) $('#next').textContent = '正在连接零件并检查设计，有问题我会先尝试修正…';
    const p = await call('prepare_study', { source, ...(useModel ? {provider:selected} : {}), ...(controls ? {controls:true} : {}) });
    if (source !== (draft?.save_key || draft?.id)) return;
    if (!controls) delete draft.designIssue;
    showStudy(p, source, controls);
  } catch (e) {
    if (useModel || controls) designProblem(e.message);
    else notice(e.message);
  } finally { lock(false); if (useModel || controls) {showCanvas();renderChat();} }
}

async function adjustStudy(text) {
  if (busy || !draft?.study) return;
  if (!allowed("draw")) return permissionSettings("draw");
  const name = draft.id;
  lock(true);
  try {
    const preview = await call("adjust_study",{name,expected_version:draft.version,work_mode:modeId,text});
    if (name!==draft?.id) return;
    showStudy(preview, name, false);
  } catch (e) {
    notice(e.message);
  } finally { lock(false); }
}
function showStudy(p, source, controls) {
    const plain = p.type === 'graph' && plainDesign();
    const change = p.pcb_revision;
    const background = p.live_unavailable ? '<p class="caution" role="status">'+esc(p.live_unavailable)+'</p>' : '';
    const stack = p.layers > 2 ? '内层可参与布线。若编辑器仅启用信号层，将在空板补齐约 1.6 mm 对称 FR4 评审叠层（外铜 35 μm、内铜 18 μm）。请另行核对参考平面、回流、阻抗和板厂叠层。' : '';
    const layers = p.layers ? `<p class="caution"><b>${p.suggested_layers ? "模型建议 " : "已指定 "}${p.layers} 层 PCB 初版</b> · ${esc(p.layer_reason || '')}${stack}</p>` : '';
    const detail = '<ul>'+serialList(p.notes)+'</ul>'+(p.connections?.length ? '<h4>接线记录</h4><ul>'+serialList(p.connections)+'</ul>':'');
    const intro = p.type === 'placement' ? '<p>这一步只预览零件位置，不会接线。</p>' : '<p>将用 '+p.parts+' 个零件绘制一块 '+p.board_mm.join(' × ')+' 毫米的电路板，同时保存 ' + p.pages + ' 页原理图。</p>' +
      layers +
      (p.nominal_mm ? '<p class="board-spec">双层 FR-4 · 板厚 '+esc(String(p.nominal_mm))+' mm · 外层 1 oz</p>' +
        (p.pcb_request?.length ? '<p>按你的要求核对'+esc(p.pcb_request.join('、'))+'。尺寸上限和下限已计入板边加工公差。</p>' : '') : '') +
      (change ? '<div class="pcb-package"><b>按原版改尺寸</b><p>'+esc(change.text)+'</p><p>原版为 '+esc(change.before_mm.join(" × ")+" mm，板厚 "+change.before_nominal_mm+" mm")+'。保留物料、接线和动作。'+(change.keep_routing ? '只改介质厚度，保留原有器件位置、走线、过孔和地铜。' : change.reuse_components ? '保留原理图和板上器件身份，不重复导入。按新板框重新布局、布线和铺铜。' : '复用原理图，重新布局布线。')+'新尺寸以本次预览为准，原模型说明中的旧尺寸仅供追溯。</p><p>确认后用嘉立创 EDA 重开检查，在新目录核对并打包 PCB 资料。不会覆盖原版或下单。</p></div>' :
      p.pcb_files_available ? '<div class="pcb-package"><label><input type="checkbox" id="includePcbFiles" checked> 同时核对并打包 PCB 设计资料</label><p>独立重开通过后，用副本核对物料、贴装坐标、制板层和钻孔。只保存在本机，不上传或下单。</p></div>' : '') +
      (p.outputs ? `<p><b>本次生成</b> · ${esc(outputSummary(p.outputs))}</p>${p.outputs.firmware ? firmwareReview(p.firmware) : ''}${p.outputs.case_check && !env.freecad ? '<p>未找到 FreeCAD，装配检查无法运行。</p>' : ''}${p.outputs.compile && !env.settings.available.platformio ? '<p>未找到 PlatformIO，无法编译，将保留源码。</p>' : ''}${supplyReview(p.supply)}` : '') +
      (p.implementation_gaps?.length ? '<div class="caution" role="alert"><b>方案与实接电路有差异</b><ul>'+serialList(p.implementation_gaps)+'</ul></div>' : '') +
      (p.control_panel && !p.control_panel.revised ? '<p>'+esc(p.control_panel.label)+'</p>' : '') +
      (p.corrected_notes?.length ? '<div class="caution"><b>已按实接核对</b><ul>'+serialList(p.corrected_notes)+'</ul></div>' : '') +
      (p.usage ? '<p>'+esc(p.usage)+'</p>' : '') +
      (p.pending_pins?.length ? '<p class="caution">这些脚尚未接线，绘图时会保留浮空并交由 ERC 检查。模型说明里的 NC 不会自动标到图上。<br>'+esc(p.pending_pins.join("、"))+'</p>' : '') +
      (p.off_target ? '<p class="caution">计算结果尚未达到目标，不建议制作。</p>' : '');
    const revision = p.edit ? editSummary(p.edit) + '<p>坐标以板框左下角为原点，向右、向上为正，正角度为逆时针。保留原版、器件和网表，在新工程中重新绘制'+(p.type==='graph'?'并重新布线。旧走线不会复制。':'。')+'</p>' : '';
    dialog(p.edit ? '确认微调' : plain && !controls ? '准备好画板了' : p.title, '<div class="part-form">'+testNotice(p)+revision+intro+background+(p.edit || (plain && !controls) ? '<details><summary>查看设计细节</summary>'+detail+'</details>' : detail)+'<p>新工程会保存在本机，不会覆盖已有文件。</p><button type="button" class="primary" id="buildStudy">'+(background ? '确认在后台生成 PCB' : p.edit?'确认生成微调副本':p.type==='placement'?'仅生成封装布局':controls?'生成输入电路初版':plain?'生成电路板':'按此方案生成 PCB')+'</button> '+btn('close','返回','outline')+'</div>', 'pad-confirm');
    $('#buildStudy').onclick = async () => {
      if (busy || !modal.open || source !== (change ? draft?.id : (draft?.save_key || draft?.id))) return;
      if (p.edit && (workMode!=="tune" || words.value.trim()!==p.edit.request))
        return notice("微调要求或工作模式已变化，请重新预览。");
      modal.close(); lock(true);
      try {
        const job = await call('start', {ticket:p.ticket, ...(background ? {live:false} : {}), ...(change || (p.pcb_files_available && $('#includePcbFiles')?.checked) ? {pcb_files:true} : {})});
        if (p.edit) words.value = "";
        await watch(job);
      }
      catch (e) { notice(e.message); } finally { lock(false); }
    };
}

function requiresLayout(d) {
  return d?.external?.requires_layout;
}
function externalLines(plan) {
  return plan.items.map(x => `${x.label} · ${x.quantity ? x.quantity + " 件" : "数量待定"} · ${x.check}`);
}
function externalView(d) {
  const plan = d.external;
  if (!plan) return "";
  const mx = d.panel?.mx;
  if (mx) {
    const native = !!d.audit;
    const hint = freecadHint() || (native && (!d.audit.solid || !d.audit.exported || !d.mx_binding?.available) ? "缺少通过检查的板件或结构 STEP，暂不能联合装配。" : "");
    const refs = d.mx_binding?.keys || d.panel.keys;
    const mounting = mx.socket ? `${Number(mx.count)} 个底面热插拔轴座 C2803348，另购轴体。轴座孔径及焊盘须对照实购版本复核。` : "顶面焊接 C3316924 兼容封装，三脚轴不使用两侧定位孔。";
    return `<section class="payload" id="externalParts"><b>自购与装配 · ${Number(mx.legs)} 脚 MX</b>
      <p>${Number(mx.count)} 颗轴体、${Number(mx.count)} 个 1U 键帽 · 键距 ${Number(mx.pitch_mm)} mm · 定位板厚 1.5 mm，方孔 14 mm</p>
      <p>${mounting} ${native ? "请对照原生全量 BOM，避免重复采购。" : "生成后按实际板位复核。"}</p>
      <details><summary>${native ? "原生 PCB 键心 · 左下为原点，单位 mm" : "预计位号"}</summary>${refs.map(k=>`<p>${esc(k.ref)} ${k.centre_mm ? esc(k.centre_mm.join(", ")) : ""}</p>`).join("")}</details>
      ${hint ? `<p>${hint}</p>` : btn("externalStep", native ? "按原生 PCB 匹配模型" : "独立预览本地模型", "outline")}</section>`;
  }
  let layout = "";
  if (plan.centres_mm.length) {
    const hint = freecadHint();
    const [w,h] = plan.size_mm, s = (plan.pitch_mm || 1) - 1;
    const cells = !plan.pitch_mm ? `<rect width="${w}" height="${h}" fill="#fff" stroke="#76af9b" stroke-width=".5"/>` : plan.centres_mm.map(([x,y],i) =>
      `<rect x="${x-s/2}" y="${y-s/2}" width="${s}" height="${s}" fill="#fff" stroke="#76af9b" stroke-width=".25" rx="1.5"/><text x="${x}" y="${y+1}" text-anchor="middle" font-size="3.5" fill="#134c45">K${i+1}</text>`).join("");
    layout = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="124" role="img" aria-label="装配预留区">${cells}</svg>
      <details><summary>预留区 ${w} × ${h} mm · 查看中心坐标</summary><p>${plan.centres_mm.map(([x,y],i)=>`位置 ${i+1} (${x}, ${y})`).join(" · ")}</p></details>
      ${hint ? `<p>${hint}</p>` : btn("externalStep", "匹配本地 STEP 模型", "outline")}`;
  }
  return `<section class="payload" id="externalParts"><b>自购与装配 · 不计入贴片采购</b>${externalLines(plan).map(t=>`<p>${esc(t)}</p>`).join("")}${layout}<small>${esc(plan.note)}</small></section>`;
}
async function externalStep() {
  const source = draft?.id || draft?.save_key || draft?.ticket;
  if (!source || !draft.external?.centres_mm.length || !allowed("step")) return;
  const work_mode = modeId, native = !!draft.panel?.mx && !!draft.audit;
  const roles = draft.external.items.filter(x=>!(draft.external.pitch_mm && x.role==="other") && !(native && x.role==="socket"));
  let items;
  try { ({items} = await call("model_library", {work_mode})); }
  catch(e) { dialog("本地模型库", `<p>${esc(e.message)}</p>`); return; }
  const fields = roles.map(({role,label})=>`<label>${esc(label)}<select data-role="${esc(role)}"><option value="">选择本地 STEP…</option>${items.filter(m=>m.role===role).map(m=>`<option value="${esc(m.id)}">${esc(m.name)} · ${esc(m.id.slice(0,10))}</option>`).join("")}</select></label>`).join("");
  dialog(native ? "原生 PCB 键区装配" : "独立装配 · 不含 PCB", `<p>${native ? "使用独立重开的原生板位、结构件及板上轴座（如有）。仅检查键区。" : "按预留区装配，检查静态相交。"} 每类选一个可信且与实物相符的模型，所有位置复用。</p>
    <p>指定版本的 Keyboardio 五脚轴与 1U R1 键帽自动对齐。其他 STEP 须已定位：键心或预留中心为 XY 原点，PCB 顶面 Z=0，正 Z 向上。</p>
    <div id="externalChoices">${fields}</div>
    <label class="model-cache"><input type="checkbox" id="rememberModels"> 将新选的模型副本保存在本机，下次可复用</label>
    <button id="forgetModel" class="outline" disabled>移除一个已选副本</button>
    <p class="sub">不上传模型，不修改原始文件或原生工程。下载包包含所选模型的几何数据。</p>
    <button id="chooseExternal" class="primary">选择模型并组装</button><p role="status" id="externalResult"></p>`);
  const pick = $("#chooseExternal"), status = $("#externalResult"), forget = $("#forgetModel");
  const selects = [...document.querySelectorAll("#externalChoices select")];
  const chosen = () => selects.filter(s=>s.value);
  $("#externalChoices").onchange = () => { forget.disabled = chosen().length !== 1; };
  forget.onclick = async () => {
    const [field] = chosen();
    if (!field || !confirm(`仅移除本机库副本「${field.selectedOptions[0].text}」？源文件不受影响。`)) return;
    forget.disabled = pick.disabled = true;
    try {
      await call("forget_model", {work_mode,role:field.dataset.role,model_id:field.value});
      return await externalStep();
    } catch(e) { status.textContent = e.message; }
    finally { forget.disabled = pick.disabled = false; }
  };
  pick.onclick = async () => {
    pick.disabled = forget.disabled = true;
    const selected = Object.fromEntries(chosen().map(s=>[s.dataset.role,s.value]));
    const remember = $("#rememberModels").checked;
    selects.forEach(s=>s.disabled=true);
    $("#rememberModels").disabled = true;
    status.textContent = "等待本地文件选择和 FreeCAD 回读…";
    try {
      const result = await call("external_step", {source, work_mode, selected, remember});
      if (result.cancelled) { status.textContent = "已取消，未修改草案。"; return; }
      if (!modal.open || !status.isConnected) return;
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([Uint8Array.from(atob(result.zip), c=>c.charCodeAt(0))], {type:"application/zip"}));
      link.download = "ALECE-assembly.zip";
      link.textContent = "下载装配 STEP 和模型对应表";
      const overlaps = Object.values(result.report.overlap_mm3).some(v=>v>0);
      status.textContent = `已回读 ${result.report.instances} 个实例。${overlaps ? "检测到实体相交，请核对基准与配合。" : "未检测到静态相交，仍需验证行程和配合。"}`;
      const fit = result.report.fit;
      if (native) {
        const collisions = Object.entries(result.report.overlap_mm3).filter(([,v])=>v>0).map(([k,v])=>`${k}: ${v} mm³`);
        const springs = Object.values(fit.spring_overlap_mm3).flat();
        status.textContent = `已回读 ${result.report.solids} 个实体。键区刚体与 ${fit.travel_mm} mm 键帽行程包络${fit.clearance_passed ? "检查通过" : "未通过"}。轴帽最近距离 ${fit.switch_cap_gap_mm} mm。` +
          (collisions.length ? `干涉：${collisions.join("；")}。` : "") +
          (springs.length ? `轴座距下壳最近 ${fit.socket_case_min_gap_mm} mm。弹片单片最大几何交叠 ${Math.max(...springs)} mm³，须试插确认接触。` : "") +
          (fit.excluded_refs.length ? `未纳入：${fit.excluded_refs.join("、")}。` : "") + "未验证内部运动或实物配合。";
      }
      status.append(document.createElement("br"),link);
      modal.addEventListener("close",()=>URL.revokeObjectURL(link.href),{once:true});
      pick.hidden = true;
    } catch(e) { status.textContent = e.message; }
    finally { if (pick.isConnected && !pick.hidden) { pick.disabled = false; $("#rememberModels").disabled = false; selects.forEach(s=>s.disabled=false); forget.disabled = chosen().length !== 1; } }
  };
}
function hardwareLines(h, panel = null) {
  const identity = env.settings?.controller_defaults?.[h.mpn];
  const part = identity ? `${h.mpn} · ${identity[2]} · ${identity[4]} · ${identity[5]}（优选绑定，需查库核对）` : `${h.mpn} · ${h.family}`;
  const lines = [`主控：${part}`, `供电：${h.power}`, `音频：${h.audio === 'none' ? '无' : h.audio}`, `固件：${h.firmware}`];
  if (h.form) lines.splice(1, 0, `主控形态：${h.form === "module" ? "模组 / 核心板" : "裸芯片"}`);
  // Architecture prose predates the action graph and may describe a different layout.
  if (panel) return [...lines, `实体按键：${panel.keys.length} 键，${new Set(panel.keys.map(k => k.y)).size} 排`];
  return [...lines, `连接方案：${h.topology}`, `选型理由：${h.reason}`, `备选与取舍：${h.alternative}`];
}
function systemReview(d) {
  const design = d.system_design;
  if (!design) return '';
  const count = design.catalog?.length || 0;
  const stages = { system_bom: "物料", pin_allocation: "引脚分配", system_wiring: "接线", system_review: "独立复核" };
  const calls = d.design_calls?.map(c => (stages[c.stage] || c.stage) + (c.status === "ok" ? "" : "（未采纳）")) || [];
  const proposed = Object.entries(design.pin_allocation?.suggested || {}).map(([pin, net]) => {
    const [ref, pad] = pin.split(".");
    const connected = design.devices?.[ref]?.pins?.[pad];
    const actual = connected === undefined ? "底稿未完成" : connected === null ? "NC" : connected;
    return `${pin} · 建议 ${net} · 底稿 ${actual}`;
  });
  const modules = Object.entries(design.external_ports || {}).map(([ref,p]) => `${p.sku} · ${p.lcsc_code ? `立创 ${p.lcsc_code}（库存待核）` : "采购渠道待核"} · ${p.module} → ${ref} (${p.header}) · ${p.nets.join(" / ")} · ${p.note}`);
  const parts = design.assignments?.map(p => `${p.refs.join('、')} · ${p.mpn} · ${p.reason}`) || [];
  const lines = Object.entries(design.signals || {}).map(([pin, value]) => `${pin} → ${value.net} · ${value.role}`);
  const access = Object.entries(design.mechanical || {}).map(([ref, value]) => `${ref} · ${value}`);
  return `<section class="payload"><b>整机设计底稿</b><p>${esc(d.message)}</p>
    ${calls.length && (workMode === "pro" || workMode === "super") ? `<p>本轮整机请求 ${calls.length} 次 · ${esc(calls.join(' → '))}</p>` : ''}
    ${proposed.length ? `<details><summary>引脚建议与底稿实接对照</summary><ul>${serialList(proposed)}</ul></details>` : ''}
    ${design.pin_allocation?.note ? `<p>${esc(design.pin_allocation.note)}</p>` : ''}
    ${billReview(design.bill_reviews)}
    ${originalModelReview(design.model_reviews)}
    ${design.core_review ? `<p>${esc(design.core_review)}</p>` : ''}
    ${design.electrical_review?.output_revision ? '<p>'+esc(design.electrical_review.output_revision.actual)+'</p>' : ''}
    ${design.electrical_review?.implementation_gaps?.length ? '<div class="caution"><ul>'+serialList(design.electrical_review.implementation_gaps)+'</ul></div>' : ''}
    ${design.renumbered?.length ? `<details open><summary>重复位号已调整，请核对</summary><ul>${serialList(design.renumbered.map(row=>row.mpn+' · '+row.original+' → '+row.assigned))}</ul></details>` : ''}
    ${modules.length ? `<details open><summary>独立装配模块与载板线序（按 1 脚起，接线及装配待核实）</summary><ul>${serialList(modules)}</ul></details>` : ''}
    ${count ? `<details><summary>查库 ${count} 种 · 候选器件与用途</summary><ul>${serialList(parts)}</ul></details>` : ''}
    ${lines.length ? `<details><summary>固件信号与装配要求</summary><ul>${serialList([...lines, ...access])}</ul></details>` : ''}
    ${design.issues?.length ? '<p>尚有未解决的设计约束，详见导出的底稿。</p>' : ''}</section>`;
}
function hardwareView(d) {
  if (!d.hardware) return '';
  const original = d.initial_hardware;
  const comparison = original ? `<p>整机设计采用 ${esc(d.hardware.mpn)}。独立选型 ${esc(original.mpn)} 未用于绘制。</p><details><summary>查看原方案和取舍</summary><ul>${hardwareLines(original).map(v => `<li>${esc(v)}</li>`).join('')}</ul></details>` : '';
  return `<section class="payload">${comparison}<b>${d.product ? '本次实现' : '硬件选型 · 模型建议'}</b><ul>${hardwareLines(d.hardware, d.panel).map(v => `<li>${esc(v)}</li>`).join('')}</ul>
  ${d.product || d.system_design ? '' : '<p>可按当前选型核对整机连接、固件信号和装配要求，不会自动替换主控。</p>'}</section>${systemReview(d)}`;
}
function systemCanvas(d) {
  if (d.fabrication)
    return fabCanvas(d.fabrication, d.placement, d.first_article);
  if (d.placement) return layoutCanvas(d.placement);
  const { plan, pending, budget } = d.architecture;
  const context = d.delivery?.context;
  const checks = context?.checks ?? plan.checks;
  const blocks = plan.blocks
    .map(
      (b, i) =>
        `<li><span>${String(i + 1).padStart(2, "0")}</span><div><b>${esc(b.name)}</b><p>${esc(b.incoming)} <strong>→</strong> ${esc(b.outgoing)}</p>${b.note ? `<small>模型备注：${esc(b.note)}</small>` : ""}${b.exclude ? `<small>模型列出的排除项：${esc(b.exclude)}</small>` : ""}</div></li>`,
    )
    .join("");
  const estimate = budget
    ? `<section class="payload"><b>原始数据量 · ${Number(budget.mb_s)} MB/s</b><p>${Number(budget.channels)} 路 × ${Number(budget.samples_per_second).toLocaleString("en-US")} 次/秒 × ${Number(budget.bits)} 位 = ${Number(budget.mbit_s)} Mbit/s</p><small>按输入值连续、紧密打包估算，不含帧头、时间戳、对齐或重传。不能据此确认接口可用。</small></section>`
    : "";
  const [goal, ...updates] = d.text.split("；补充：");
  const guided = hasGuide(d) && !d.parts && plainDesign();
  const technical = `${estimate}<ol class="system-flow">${blocks}</ol>`;
  const progress = readyStudy(d) ? studyIntro(readyStudy(d), d.delivery.copper_layers) : canBuildInterface(d)
    ? `可独立生成 ${d.delivery.signals.length} 路信号缓冲子板。只处理控制信号，不包含电源转换和负载驱动。`
    : d.pad_review
      ? "已核对副本中的焊盘和连接。器件还没有摆放、布线。"
      : d.active_sheet
        ? "已绘制并重开部分原理图。还不是一块完整的电路板。"
        : d.io_trial?.check
          ? "只核对了按键和指示灯的接线。控制板和程序仍需另行验证，尚未绘图。"
          : d.wiring
            ? "已试算部分接线。请先看检查结果，还没有生成整板。"
            : d.parts
              ? "已查到候选器件，可以核对封装和引脚。"
              : pending.length
                ? "已拆分功能模块。下一步：查找板上器件，核对引脚和封装。"
                : questionSlots(d).length
                  ? `还有 ${questionSlots(d).length} 个使用细节没定。可以逐项回答，也可以直接告诉我。`
                  : "需求已整理。下面是实现思路，不是已画好的电路板。";
  const heading = `<div class="report idea" id="idea"><div class="folio">${d.pad_review ? ic("inspect") + " PCB 副本 · 布局前核对" : ic("pen") + " 设计草案"}</div><h2>${esc(goal)}</h2>
  ${updates.length ? `<div class="decided"><b>你的补充</b><ul>${serialList(updates)}</ul></div>` : ""}
  ${externalView(d)}${hardwareView(d)}
  ${context?.load ? '<p class="design-state">' + esc(context.load) + '</p>' : ""}
  ${context?.unconfirmed.length ? '<p class="caution">模型建议，尚未确认：' + esc(context.unconfirmed.join("、")) + '。不作为你的要求。</p>' : ""}
  ${!d.focus && !d.intake ? btn("downloadBrief", "导出设计底稿 · TXT", "outline") : ""}
  ${d.focus ? `<section class="payload"><b>先核对供电</b>${flow(d.focus.steps)}<p>${esc(d.focus.ask)}</p><p>${esc(d.focus.why)}</p>${btn("downloadBrief", "导出设计底稿 · TXT", "outline")}</section>` : ""}
  ${checkIntent(d)}${d.delivery?.budget ? `<section class="payload"><b>供电核算 · 按你的输入估算</b><p>${esc(d.delivery.budget)}</p><small>以此核算为准，模型草案中的供电数字未经验证。</small></section>` : ""}`;
  if (d.system_design) return `${heading}</div>`;
  if (d.alignment?.blocked)
    return `${heading}<details class="engineering"><summary>查看待修正的方案</summary>${technical}<ul>${serialList(plan.checks)}</ul></details></div>`;
  if (d.delivery?.partial_only && canBuildInterface(d) && !readyStudy(d))
    return `${heading}<p class="caution">整机规划未通过格式校验。以下只根据原话提取信号，没有采用模型的回复。</p>
    <p class="design-state">${progress}</p>${technical}<h3>子板待验证</h3><ul>${serialList(plan.checks)}</ul></div>`;
  if (plainDesign() && (d.assisted || d.designIssue || d.design_note || guided) && canDesign(d) && !canBuildInterface(d) && readyStudy(d)?.type !== 'bridge') {
    const state = d.designIssue || d.design_note ? '已保留需求和核对记录，尚未生成工程。' : d.parts ? '已查过零件资料。' : '可以开始设计了。你不需要先决定用什么零件。';
    return `${heading}<p class="design-state">${state}</p><details class="engineering"><summary>查看设计细节</summary>${technical}${partReport(d)}<ul>${serialList(checks)}</ul></details></div>`;
  }
  return `${heading}<p class="design-state">${progress}</p>
  ${padReview(d.pad_review, d.board_plans)}${sheetReview(d)}${measurementView(d)}${ioView(d)}${wiringReport(d.wiring, d.active_sheet, hasGuide(d), d.parts?.path)}${partReport(d)}
  ${guided ? "" : `<h3>建议的做法 · 还不是已确定的规格</h3>${technical}`}
  ${checks.length ? `<h3>${!readyStudy(d) && canBuildInterface(d) ? "整机验收目标 · 子板不能单独实现" : "建议的验收方法"}</h3><ul>${serialList(checks)}</ul>` : ""}
  ${guided ? `${btn("correct", ic("pen") + "和我的想法不一样", "link")}<details class="engineering"><summary>查看工程细节 · ${plan.blocks.length} 项功能</summary>${technical}</details>` : ""}
  ${pending.length ? `<details class="engineering"><summary>整板仍需设计或核对的部分</summary><p>${pending.map(esc).join("、")}</p></details>` : ""}</div>`;
}
function intakeView(d) {
  const b = d.intake;
  return `<div class="report idea" id="intake"><div class="folio">${ic("pen")} 需求底稿 · 基于你的原话</div>
    <h2>${esc(d.text.split("；补充：")[0])}</h2>
    <h3>已记录的条件</h3><ul>${serialList(b.facts)}</ul>
    <h3>设计顺序建议</h3>${flow(b.steps)}${b.insight ? `<p>${esc(b.insight)}</p>` : ""}
    <section class="payload"><b>${esc(b.ask)}</b><p>${esc(b.why)}</p></section>
    <h3>后续怎么验证</h3><ul>${serialList(b.checks)}</ul>
    ${btn("downloadBrief", "导出设计底稿 · TXT", "outline")}
    <details class="engineering"><summary>本次依据 · 尚未生成电路</summary><p>${esc(d.diagnostic)} 未使用未经核对的回复。以上来自原话和设计检查规则。</p></details></div>`;
}
function downloadBrief() {
  const plan = draft?.architecture?.plan;
  const b = draft?.intake || draft?.focus || (plan && {
    steps: plan.blocks.map(block => block.name),
    insight: "功能分解仅供核对，未确定电气连接。",
    ask: draft.architecture.pending.join("、"), why: "", checks: draft.delivery?.context?.checks ?? plan.checks,
  });
  if (!b) return;
  const body = ["ALECE · 设计底稿（不是电路图）", draft.text, "", "设计顺序建议", b.steps.join(" → "),
    "", "待核对", b.insight, b.ask, b.why, "", "建议验收", ...b.checks.map(s => "- " + s)].join("\r\n");
  const details = plan ? ["", "功能与接口建议（非接线表）", ...plan.blocks.map(x =>
    `${x.name}：${x.incoming} → ${x.outgoing}`)] : [];
  if (draft.hardware) details.push("", draft.panel ? "本次实现" : "硬件选型 · 模型建议", ...hardwareLines(draft.hardware, draft.panel));
  if (draft.system_design) details.push('', '整机设计记录（仅供复核，不是生产文件）', JSON.stringify(draft.system_design, null, 2));
  const ext = draft.external;
  if (ext) details.push("", "自购与装配（不计入贴片采购）", ...externalLines(ext), ext.note,
    ...(ext.size_mm ? [`预留区 ${ext.size_mm.join(" × ")} mm`] : []),
    ...ext.centres_mm.map(([x,y],i)=>`位置 ${i+1} · 中心 (${x}, ${y}) mm`));
  const context = draft.delivery?.context;
  if (context?.load) details.push("", context.load);
  if (context?.unconfirmed.length) details.push("模型建议，非用户要求：" + context.unconfirmed.join("、"));
  if (draft.parts?.results?.length) {
    details.push("", "器件查库记录（候选，不是已选物料）",
      ...draft.parts.results.map(x => `${[x.part?.mpn || x.mpn, x.part?.code].filter(Boolean).join(" · ") || "候选"} · ${x.status === "observed" ? "已回读" : "待核实"}`));
  }
  const a = document.createElement("a");
  a.download = "ALECE-设计底稿.txt";
  a.href = URL.createObjectURL(new Blob(["\uFEFF", [body, ...details].join("\r\n")], { type: "text/plain;charset=utf-8" }));
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function freecadHint() {
  if (!allowed("step"))
    return workMode === "tune"
      ? tr("微调模式不运行 FreeCAD。", "FreeCAD is unavailable in Fine-tune mode.")
      : tr("FreeCAD 已关闭，可在「设置 → 工作模式」中启用。", "Enable FreeCAD in Settings → Work modes.");
  if (!env.freecad)
    return tr("未找到 FreeCAD，请在「设置 → 本机工具」中配置。", "Set the FreeCAD path in Settings → Local tools.");
  return "";
}
function casePreview(flags) {
  if (!flags.case) return "";
  if (!flags.case_check) return tr("仅生成外壳源文件，未选择装配检查。", "Enclosure source only. Fit checks are off.");
  const hint = freecadHint();
  return hint
    ? hint + tr("本次仅生成 OpenSCAD 外壳源文件，不进行基本装配检查。", " Only OpenSCAD sources will be generated. Assembly checks will not run.")
    : tr("生成时自动调用 FreeCAD 检查上下壳及键帽静止和按下时的干涉，输出并回读 STEP、STL。", "FreeCAD will check the case and keycaps at rest and pressed, then verify STEP and STL files.");
}
function deliveryChecks(d) {
  const a=d.audit, fit=a?.assembly, cam=a?.cam;
  if (!fit || !cam) return '';
  const states={skipped:'未运行',external_mx:'需匹配自购轴体和键帽',disabled:'已关闭',unavailable:'未找到工具',review:'有警告，需复核',screened:'初筛完成',incomplete:'模型信息不足',collision:'检测到干涉',failed:'检查失败',export_failed:'缺少原生 STEP',rendered:'已渲染',source_only:'仅源码',bundled:'已附校验过的运行时',invalid_cache:'缓存校验失败，未附运行时',not_cached:'未附运行时'};
  const status=k=>esc(states[k] || '未确认');
  const names={GTL:'顶层铜',GBL:'底层铜',GTS:'顶层阻焊',GBS:'底层阻焊',GKO:'板框',GTO:'顶层丝印',GBO:'底层丝印',GTP:'顶层锡膏',GBP:'底层锡膏'};
  const image=(name,url)=>`<figure><img width="100%" loading="lazy" alt="${esc(name)}" src="${esc(url)}"><figcaption>${esc(name)}</figcaption></figure>`;
  const details=[...(fit.missing||[]).map(k=>'缺少模型：'+k),...(fit.invalid||[]).map(k=>'无效实体：'+k),...(fit.model_conflicts||[]),...(fit.intersections_mm3||[]).map(([x,y,v])=>`${x} 与 ${y} 干涉 ${v} mm³`), ...(cam.warnings||[])];
  return `<section><h3>工程复核</h3>${fit.status === "not_requested" ? "" : `<p>PCBA：${status(fit.status)} ${fit.expected ? `· 位号匹配 ${Number(fit.matched)}/${Number(fit.expected)}`:''} · Blender：${status(fit.render)}</p>`}
  <p>Gerbonara：${status(cam.status)}${a.runtime === "not_requested" ? "" : ` · 程序：${status(a.runtime)}，未烧录`}</p>
  ${a.compilation === "unsupported" ? '<p>此固件框架不支持本机编译，仅提供源码。</p>' : ''}
  ${d.panel.audio?'<p class="caution">无源输出接低阻耳机时音量可能不足。先用假负载测试，不要直接佩戴试听。</p>':''}
  ${details.length?`<details><summary>查看 ${details.length} 项复核记录</summary><ul>${details.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>`:''}
  ${d.views?.assembled?image('整机示意 · 缺失或无效的模型未补齐',d.views.assembled)+image('爆炸装配图',d.views.exploded):''}
  ${Object.entries(d.layers||{}).map(([k,url])=>`<details><summary>${esc(names[k]||k)} · ${esc(k)}</summary>${image(k,url)}</details>`).join('')}</section>`;
}
function productCanvas(d) {
  const spec=d.product, p=d.panel;
  const flags = d.outputs || policy().outputs;
  if (!spec) return `<div class="report idea"><h2>整机需求还没有全部覆盖</h2><p>${esc(d.text)}</p>${externalView(d)}<p class="caution">${esc(d.message)}</p></div>`;
  const labels={ctrl_c:'复制',ctrl_v:'粘贴',ctrl_z:'撤销',ctrl_s:'保存',kick:'底鼓',snare:'军鼓',hat:'闭镲',open_hat:'开镲',clap:'拍手',tom:'嗵鼓',floor:'落地鼓',crash:'吊镲',click:'节拍',bell:'铃声',increment:'加一',decrement:'减一',reset:'归零'};
  const dial={tempo:'节拍速度，按下开关节拍器',volume:'音量',arrows:'方向键',counter:'计数',none:'无'}[spec.dial];
  const cap=Number(p.cap_mm ?? 16);
  const keys=p.keys.map(k=>`<rect x="${Number(k.x)-cap/2}" y="${Number(k.y)-cap/2}" width="${cap}" height="${cap}" rx="2" fill="#e2eee9"/><text x="${Number(k.x)}" y="${Number(k.y)+1}" text-anchor="middle" font-size="3" fill="#162f35">${esc(labels[k.action] || k.action)}</text>`).join('');
  const display = !p.screen ? '无' : spec.counter ? '计数' : spec.dial === 'tempo' ? '节拍速度' : spec.dial === 'volume' ? '音量' : '按键序号';
  return `<div class="report idea native-view" id="idea"><div class="folio">交互设计 · ${d.audit?'已保存':'待生成'}</div><h2>${esc(d.text)}</h2>${testNotice(d)}${externalView(d)}
  <svg viewBox="0 0 ${Number(p.width)} ${Number(p.height)}" width="100%" role="img" aria-label="面板布局示意"><rect width="100%" height="100%" fill="#244146" rx="4"/><g fill="#fcce8c"><text x="12" y="6" font-size="4">USB</text>${p.audio?'<text x="32" y="6" font-size="4">耳机</text>':''}${p.dial?`<circle cx="${Number(p.dial[0])}" cy="${Number(p.dial[1])}" r="7"/>`:''}${p.screen?`<text x="36" y="57" font-size="5">${spec.dial==='tempo'?Number(spec.tempo)+' BPM':'显示屏'}</text>`:''}</g>${keys}</svg>
  <p>面板示意 · ${Number(p.width)} × ${Number(p.height)} mm 板框 · 键距 ${Number(spec.pitch_mm)} mm · 键面 ${cap} × ${cap} mm</p>
  ${d.case_mm ? `<p>外壳长宽 ${d.case_mm.map(Number).join(' × ')} mm，不含插头和线缆。实际携带空间待确认。</p>` : ''}
  ${hardwareView(d)}<p>${d.hardware ? esc(d.hardware.mpn) : "历史交互方案"}${p.audio?' · 仅有线耳机':''} · 旋钮：${esc(dial)} · 显示：${display}</p>
  <details><summary>查看模型的设计取舍（以面板图为准）</summary><p>${esc(spec.rationale)}</p></details>
  <p>嘉立创 EDA 专业版原生工程 · ${esc(outputSummary(flags))}</p>
  <p>${d.audit ? `原生回读：${Number(d.audit.nets)} 个网络、${Number(d.audit.ratlines)} 条飞线、ERC ${Number(d.audit.erc)}、DRC ${Number(d.audit.drc)}。${esc(d.message)}` : flags.case_check && p.mx && !freecadHint() ? "生成时先检查定位板和键帽行程包络；实际自购模型请在生成后匹配。" : casePreview(flags)}</p>
  ${deliveryChecks(d)}
  ${d.pages ? `<div class="actions">${btn('studyPage','PCB','outline',0)}${d.pages.map((_,i)=>btn('studyPage','原理图 '+(i+1),'outline',i+1)).join('')}</div><div class="native-preview"><img alt="原生工程预览" id="studyPreview" src="${d.layout}"></div>`:''}
  <p class="caution">${!env.eda&&!d.id?'未找到嘉立创 EDA 专业版，请在设置 → 本机工具中配置。':'未完成 CAM、代焊、烧录与试装验收，不可直接下单。'}</p></div>`;
}
function projectCanvas(d) {
  if (d?.kind === 'product') return productCanvas(d);
  if (d?.study) return studyCanvas(d);
  if (d?.intake) return intakeView(d);
  if (d?.architecture) return systemCanvas(d);
  if (d?.state === "concept") {
    const b = d.brief;
    if (!b)
      return `<div class="report idea" id="idea"><div class="folio">${ic("pen")} 需求记录 · 原话</div><h2>${esc(d.text)}</h2><p>仅保存了这段文字，尚未生成设计方案。</p></div>`;
    return (
      '<div class="report idea" id="idea"><div class="folio">' +
      ic("pen") +
      " 设计草案 · " +
      (d.provider ? "模型建议" : "历史记录") +
      "</div><h2>" +
      esc(b.goal) +
      (d.provider
        ? "</h2><h3>待确认的功能模块</h3><ul>"
        : "</h2><h3>先想一想</h3><ul>") +
      serialList(b.blocks) +
      "</ul><h3>还需明确</h3><ol>" +
      serialList(b.questions) +
      "</ol><h3>后续检查</h3><ul>" +
      serialList(b.checks) +
      '</ul><p class="caution">这是一份需求记录，不是已验证的设计、网表或 PCB。</p></div>'
    );
  }
  const p = d?.proposal;
  if (p && moduleType(d))
    return (
      '<div class="report idea"><div class="folio">' +
      ic("pen") +
      " 设计预览 · 尚未绘制</div><h2>" +
      esc(p.title) +
      "</h2>" +
      (d.kind === "circuit" ? circuitView(d) : flow(p.functions)) +
      "<h3>" +
      {
        circuit: "排针脚序与逐件连接",
        keys: "从左到右",
        chain: "信号路径",
        bus: "外设端口",
      }[d.kind] +
      "</h3><ol>" +
      serialList(p.details) +
      "</ol><h3>设计条件</h3><ul>" +
      serialList(p.notes) +
      "</ul><p>" +
      p.board_mm.join(" × ") +
      " mm · " +
      p.parts +
      " 件元件 · 双层布线</p></div>"
    );
  if (p)
    return (
      '<div class="blank">' +
      device(p.features.light) +
      "<small>功能示意 · 尚未绘制</small><h3>" +
      p.functions.map(esc).join("、") +
      "</h3><p>" +
      p.board_mm.join(" × ") +
      " mm · " +
      p.layers +
      " 层 · " +
      p.parts +
      " 件主板元件</p></div>"
    );
  return startSheet();
}
function projectNext(d) {
  if (testProject(d)) return '<div class="actions">'+btn('folder','打开测试工程目录','primary')+'</div>';
  if (d?.kind === 'product') return '<div class="actions">' + (d.id ? btn('folder','打开工程目录','primary') : d.ticket && allowed('draw') ? `<button class="primary" data-act="start" id="start" ${env.eda?'':'disabled'}>确认生成工程</button>` : '') + btn('edit','编辑需求','outline') + '</div>';
  if (d?.study) {
    const verified = d.preflight?.status === "review" && packageEdition(d.preflight.package);
    return '<div class="actions">'+(verified
      ? btn("copyPcbProject",tr("新建编辑副本","Create working copy"),"primary") + btn("folder",tr("查看原件目录","Original folder"),"outline")
      : btn("folder",tr("打开工程目录","Open project folder"),"primary"))
      +(d.can_resume === false ? '' : btn('resumeIdea','回到设计方案','outline'))+'</div>';
  }
  if (d?.placement) return "";
  if (d?.state === "separate")
    return btn("independent", "带着需求新建", "outline");
  if (d?.state === "concept") {
    if (d.alignment?.blocked)
      return (base ? systemCanvas(d) : "") + correctionActions(d);
    if (requiresLayout(d)) return (base ? systemCanvas(d) : "") +
      `<div class="actions">${d.save_key ? btn("saveBrief", "保存草案", "primary") : ""}${env.eda && allowed("parts") ? btn("partDialog","查找板上器件","outline") : ""}${btn("edit","修改需求","outline")}</div>`;
    if (d.system_design) {
      const ready = d.system_design.devices && d.save_key && allowed('draw') && allowed('parts') && env.eda;
      return '<div class="actions">' + (ready ? btn('prepareSystem','核对并预览 PCB','primary') : '') + btn('downloadBrief','导出整机底稿',ready ? 'outline' : 'primary') + btn('edit','修改需求','outline') + '</div>';
    }
    if (d.hardware && canDesign(d) && allowed('parts') && allowed('draw')) return '<div class="actions">' + btn('designOutline','开始整机设计','primary') + btn('edit','修改需求','outline') + '</div>';
    const guided = hasGuide(d);
    const study = readyStudy(d);
    const needsWiring = d.delivery?.copper_layers > 2 || (d.delivery?.layer_options?.length && !d.delivery.layer_options.includes(2));
    const inputs = !needsWiring && study?.type === 'placement' && d.delivery.input_option;
    if ((plainDesign() || inputs) && canDesign(d) && (!canBuildInterface(d) || d.designIssue || inputs) && (!study || study.type === 'placement')) {
      const issue = d.designIssue || (d.design_note && !d.auto_study ? d.design_note : '');
      const scope = inputs && [inputs.keys && `${inputs.keys} 个轻触按键`, inputs.knobs && `${inputs.knobs} 个增量旋钮`].filter(Boolean).join('、');
      const alternate = inputs ? `<p>可单独预览 ${scope} 与 ESP32 的接线。需外接 3.3 V 稳压电源，不含固件。只查库，不调用模型。</p>` : '';
      const primary = (inputs ? btn('inputStudy','预览实体输入电路','primary') : '') +
        (issue ? btn('edit','编辑需求','outline') : inputs ? btn('designOutline','让模型重新选型','outline') : !study ? btn('designOutline','开始设计','primary') : btn('modelStudy','继续设计','primary'));
      return (issue ? '<p class="design-recovery" role="status">'+esc(issue)+'</p>' : '') + alternate +
        '<div class="actions">'+primary+(d.save_key ? btn('saveBrief','保存草案','outline') : '')+'</div>' +
        '<p class="sub">想改用途、大小或供电方式？直接告诉我就好。</p>' +
        '<div class="actions">'+(guided ? btn('guide','补充使用偏好','link') : '')+btn('partDialog','查看零件','link')+'</div>'+
        (study && !inputs && !issue && !needsWiring ? '<details class="engineering"><summary>更多选项</summary>'+btn('designOutline','重新选择零件','link')+btn('prepareStudy','只看零件摆放，不接线','link')+'</details>' : '');
    }
    const trialAction = study ? (study.type === 'placement' && selected ? btn('modelStudy','让模型接线并生成 PCB','primary') : '') + (needsWiring ? '' : btn('prepareStudy', study.type === 'bridge' ? '生成 PCB 初版' : '预排封装（无接线）', study.type === 'placement' && selected ? 'link' : 'primary')) + (canBuildInterface(d) ? btn('prepareInterface','仅预览信号子板','link') : '') : canBuildInterface(d)
      ? btn("prepareInterface", "预览信号子板 PCB", "primary")
      : d.io_trial && !d.io_trial.problems.length
        ? ioAction(d.io_trial)
        : !d.parts && d.measurement?.paths.length
          ? btn("measureDialog", "比较测量接法", "primary")
          : d.parts?.path && d.wiring?.state === "review" && !d.active_sheet
            ? btn("prepareSheet", "预览局部原理图", "primary")
            : "";
    const lookupFirst =
      !trialAction && !d.parts && !d.io_trial && !d.measurement &&
      env.eda && !!d.architecture;
    return (
      (d.architecture
        ? (base
            ? "<details><summary>查看系统方案</summary>" +
              systemCanvas(d) +
              "</details>"
            : "") +
          (questionSlots(d).length
            ? (study ? "<details><summary>可选：补充设计细节</summary>" : canBuildInterface(d)
                ? "<details><summary>整机的待定项 · 不影响预览子板</summary>"
                : d.architecture.pending.length
                  ? "<details><summary>可选：补充整机需求</summary>"
                  : "") +
              (d.architecture.pending.length
                ? "<h3>可选补充 · 用于完善整机方案</h3>"
                : "<h3>想请你定一下</h3>") +
              '<ol class="clarifications">' +
              serialList(openQuestions(d)) +
              "</ol>" +
              (study || canBuildInterface(d) || d.architecture.pending.length ? "</details>" : "")
            : "")
        : base
          ? "<ul>" + serialList(d.brief.questions) + "</ul>"
          : "") +
      (!d.architecture && selected && env.eda && !base && d.brief && !d.candidate ? btn('designWords', '直接按原话设计 PCB', 'primary') : '') +
      (!d.architecture && !selected
        ? btn("settings", "打开设置，接入模型后继续", "outline")
        : "") +
      (d.candidate
        ? "<p>模型建议的独立规格，可能与原话有差异。请逐项复核，选用后仍需重新预览。</p>" +
          btn("candidate", esc(d.candidate), "outline")
        : "") +
      '<div class="actions">' +
      (lookupFirst ? (selected ? btn('designOutline','选型并设计 PCB','primary') : '') + btn("partDialog", "查找候选器件", selected ? "link":"primary") : trialAction) +
      (canDesign(d) && d.parts && study?.type !== 'bridge' ? btn('designOutline', '重新选型并设计', study ? 'link' : 'primary') : '') +
      btn(
        guided ? "guide" : "refine",
        guided
          ? "逐项回答"
          : d.architecture
            ? !selected
              ? "选模型继续"
              : "补充条件"
            : "编辑需求",
        trialAction || lookupFirst ? "link" : "primary",
      ) +
      (d.save_key
        ? btn("saveBrief", "保存本地草案", "outline")
        : "<small>已保存在本机</small>") +
      "</div>" +
      (d.architecture && !lookupFirst && (!guided || env.eda)
        ? btn(
            "partDialog",
            d.parts ? "再查器件" : "查找候选器件",
            "link parts-link",
          )
        : "")
    );
  }
  if (!moduleType(d) || d.state !== "confirm") return "";
  const p = d.proposal;
  const advice = d.advice
    ? "<details><summary>模型建议 · 不计入图纸</summary><ul>" +
      serialList([
        ...d.advice.blocks,
        ...d.advice.questions,
        ...d.advice.checks,
      ]) +
      "</ul></details>"
    : "";
  return (
    '<section id="plan"><strong>' +
    esc(p.title) +
    "</strong>" +
    (d.previous && workMode !== "tune"
      ? "<p>原版：" +
        d.previous.map(esc).join(d.kind === "circuit" ? "，" : " → ") +
        "</p>"
      : "") +
    "<ol>" +
    serialList(p.details) +
    "</ol><p>" +
    p.notes.map(esc).join("<br>") +
    "</p>" +
    (d.analysis && base
      ? "<details><summary>新方案的接线与预计输出</summary>" +
        circuitView(d) +
        "</details>"
      : "") +
    advice +
    '<p class="caution">未验证实物，暂不能下单。</p>' +
    (env.eda ? "" : btn("settings", "未找到 EDA · 查看设置", "link", "tools")) +
    '<div class="actions"><button class="primary" data-act="start" id="start" ' +
    (env.eda ? "" : "disabled") +
    ">" +
    (base ? "确认生成新版本" : "确认生成新工程") +
    "</button>" +
    btn("edit", "修改需求") +
    "</div></section>"
  );
}
function moduleIntro(r) {
  const p = r.proposal,
    c = r.board.checks;
  return (
    question(r.description) +
    agentLabel() +
    (r.kind === "interface"
      ? "<p>信号缓冲子板已保存并重开核对。整机仍未完成。</p>"
      : "<p>" + esc(p.title) + "已重新打开核对。</p>") +
    (r.kind === "circuit" ? "" : flow(p.functions)) +
    (["circuit", "interface"].includes(r.kind)
      ? "<details><summary>逐脚连接</summary><ol>" +
        serialList(p.details) +
        "</ol></details>"
      : "") +
    "<p>" +
    p.notes.map(esc).join("<br>") +
    "</p>" +
    (r.source
      ? "<p>原版：" +
        r.source.functions.map(esc).join(r.kind === "circuit" ? "，" : " → ") +
        "</p>"
      : "") +
    '<div class="actions">' +
    btn("tab", "DRC " + c.drc + " · 飞线 " + c.ratlines, "link", "checks") +
    btn("tab", "物料 " + p.parts + " 件", "link", "bom") +
    (r.kind === "interface"
      ? "</div><p>这里仅核对了子板，不能接电池或负载。</p>"
      : r.kind === "circuit" || workMode === "tune"
        ? "</div><p>选择模型后，直接说明要改什么。原版不会被覆盖。</p>"
        : "</div><p>修改时，请写出完整的新配置。其他设计请点「新建工程」。</p>")
  );
}
function moduleChecks(el, r) {
  const c = r.board.checks;
  el.innerHTML =
    '<div class="report"><h2>' +
    esc(r.proposal.title) +
    ' · 设计检查</h2><p class="caution">' +
    esc(r.message) +
    "</p><dl>" +
    Object.entries({
      DRC: c.drc,
      飞线: c.ratlines,
      走线段: c.traces,
      过孔: c.vias,
      网络: c.nets,
      元件: r.proposal.parts,
    })
      .map(
        ([k, v]) => "<div><dt>" + k + "</dt><dd>" + Number(v) + "</dd></div>",
      )
      .join("") +
    "</dl>" +
    (r.kind === "circuit" ? circuitView(r) : "") +
    "<h3>已确认规格</h3><ol>" +
    serialList(r.proposal.details) +
    "</ol><h3>待人工检查</h3><ul>" +
    serialList(r.pending) +
    "</ul><p>物料表来自通过网表和焊盘核对的方案。尚未查价；未包含外接设备。工程目录下 core/execution/project 保存可编辑工程。</p></div>";
}
function moduleRole(ref, r) {
  if (!moduleType(r)) return "";
  if (r.kind === "interface") {
    if (ref === "J1") return "单独稳压的 3.3 V 输入，不能接电池。";
    if (ref.startsWith("J"))
      return Number(ref.slice(1)) % 2
        ? "逻辑输出，接高阻输入，不可接负载。"
        : "外部控制信号输入。";
    if (ref.startsWith("U"))
      return "双通道同相施密特缓冲器，处理逻辑信号，不是负载驱动器。";
    return ref.startsWith("C")
      ? "电源去耦电容。"
      : "输入下拉电阻，断开时把输入拉低。";
  }
  if (r.kind === "circuit")
    return (
      r.proposal.details.find((line) => line.startsWith(ref + " · ")) ||
      "请查看逐脚连接。"
    );
  if (ref === "J1")
    return r.kind === "chain"
      ? "信号接口。1 输入、2 和 3 接地、4 输出。"
      : "外接主控排针，不是 USB 接口。";
  if (ref.startsWith("SW"))
    return (
      "按键，功能定义为「" +
      r.proposal.functions[Number(ref.slice(2)) - 1] +
      "」，实际动作需要固件。"
    );
  if (ref.startsWith("J"))
    return (
      "扩展接口，预留给" + r.proposal.functions[Number(ref.slice(1)) - 2] + "。"
    );
  return ref[0] === "C" ? "电容。" : "电阻。";
}
async function saveIdea(noteOnly = false) {
  if ((!noteOnly && !draft?.save_key) || busy) return;
  lock(true);
  try {
    const saved = noteOnly
      ? await call("save_note", {
          text: draft?.intake ? draft.text : words.value.replace(/[\r\n]+/g, " ").trim(),
        })
      : await call("save_brief", { save_key: draft.save_key });
    env = await call("home");
    await openVersion(saved.id);
    notice(
      noteOnly
        ? "已保存原话，可从本地版本重新打开。"
        : "设计草案已保存，可从本地版本重新打开。",
    );
  } finally {
    lock(false);
  }
}

function partDialog(prefill = "") {
  if (!draft?.architecture || busy) return;
  const options = draft.architecture.plan.blocks
    .map(
      (b, i) =>
        `<option value="${i + 1}">${String(i + 1).padStart(2, "0")} · ${esc(b.name)}</option>`,
    )
    .join("");
  dialog(
    "查找候选器件",
    `<div class="part-form">
    <label>需要选型的功能<select id="partBlock"><option value="0">整个方案 · 先看关键器件</option>${options}</select></label>
    <p>嘉立创 EDA 会在独立空白工程中查库，只检索型号与编号，不改动已有图纸。结果仅供核对，${draft.parts ? "将替换本轮列表和接线草案，已保存版本不变。" : "不会直接加入电路。"}</p>
    ${!env.eda ? '<p class="caution">需要先安装嘉立创 EDA 专业版 CLI 并登录。</p>' : ""}
    ${selected && !prefill ? `<p>向 ${esc(names[selected])} 发送本轮需求和模块，另请求一次型号建议，可能计费。按清单分批查库，优先考虑有手册记录且覆盖不同功能的候选。</p>${btn("lookupParts", "让模型推荐并查库", "primary", "model")}` : !selected ? "<p>可直接输入型号查库。如需推荐，请先在设置中选择模型。</p>" : ""}
    <details ${prefill || !selected ? "open" : ""}><summary>我有指定的型号或编号</summary>
    <label>手动查库 · 不调用模型<input id="partQuery" autocomplete="off" value="${esc(prefill)}" placeholder="完整型号或立创编号，用空格隔开"></label>
    <p>可一起输入主控和外设，只有你选择后才试算接线。</p>
    ${btn("lookupParts", "按输入查库", "outline", "manual")}</details>
    <p id="partMessage" role="alert"></p></div>`,
  );
  if (!env.eda)
    modal
      .querySelectorAll("[data-act=lookupParts]")
      .forEach((b) => (b.disabled = true));
  if (prefill) $("#partQuery").focus();
}
async function lookupParts(mode) {
  if (!draft?.architecture || busy) return;
  const trial = mode === "measurement";
  const manual = mode === "manual";
  const query = trial ? "" : $("#partQuery").value.trim();
  if (manual && !query) {
    $("#partMessage").textContent = "请先输入要查询的型号或立创编号。";
    return;
  }
  if (!manual && query) {
    $("#partMessage").textContent =
      "已输入型号，请点「按输入查库」，或清空后让模型建议。";
    return;
  }
  const source = draft.save_key || draft.id;
  const params = trial
    ? { source, path: $("#measureForm input:checked")?.value }
    : {
        source,
        focus: Number($("#partBlock").value),
        query,
        provider: manual ? null : selected,
      };
  if (trial && !params.path) return;
  modal.close();
  lock(true);
  const started = Date.now();
  const wait = () => {
    $("#next").textContent =
      `${trial ? "正在核对器件和试算接线" : manual ? "正在查询嘉立创器件库" : "正在建议型号并查询嘉立创器件库"} · ${Math.floor((Date.now() - started) / 1000)} 秒，未修改图纸。`;
  };
  wait();
  const timer = setInterval(wait, 1000);
  try {
    const update = await call("find_parts", params);
    draft = { ...draft, ...update };
    delete draft.id;
    delete draft.ticket;
    delete draft.auto_draw;
    delete draft.auto_study;
    delete draft.assisted;
    delete draft.designIssue;
    delete draft.design_note;
    delete draft.io_trial;
    if (!update.bus_link) delete draft.bus_link;
    if (!update.wiring) delete draft.wiring;
    delete draft.active_sheet;
    delete draft.pad_review;
    delete draft.board_plans;
    if (!base) sessionStorage.setItem("version", "new");
    const total = draft.parts.results.length;
    const matched = draft.parts.results.filter(
      (r) => r.status === "observed",
    ).length;
    turns.push({
      reply: trial
        ? draft.wiring
          ? `<p>${esc(draft.measurement.items.map((m) => m.name).join("、"))}的接线已试算。${params.path === "external" ? "读数需要你已有的控制板。" : "已配上板载主控，仍需供电和程序。"}请看测量部分的接法，还没画图。</p>`
          : `<p class="caution">有器件未能核对，整组暂停。没有改用其他型号或删掉功能。</p>`
        : `<p>查了 ${total} 个候选，${matched} 个的符号脚号与焊盘号一一对应。请看「器件核对」中的差异和资料。${readyStudy(draft) ? studyIntro(readyStudy(draft), draft.delivery.copper_layers) : canBuildInterface(draft) ? "可以直接预览信号子板，查到的候选保留在整机草案里，不会自动接入子板。" : "保存草案可保留结果，改变设计条件后需重新核对。"}</p>`,
    });
    if (!base) {
      renderFrame();
      showCanvas();
    }
  } catch (e) {
    turns.push({
      reply: `<p class="caution preview-error" role="alert">${esc(e.message)}<br>原方案未变。</p>`,
    });
  } finally {
    clearInterval(timer);
    renderChat();
    lock(false);
    if (base && draft?.parts) {
      const details = $("#next details");
      if (details) details.open = true;
    }
    document
      .querySelector(trial ? ".measure-view" : ".parts-sheet")
      ?.scrollIntoView({ block: "nearest" });
  }
}
function partReport(d) {
  if (!d.parts) return "";
  const states = {
    not_found: "器件库未精确匹配，不代表无货或不可设计。可以自购；板上件仍需核对封装与引脚。",
    ambiguous: "有多个匹配，未自动选择。",
    family: "仅找到相近型号，需指定完整型号。",
    mismatch: "复查时型号或编号不符。",
    unavailable: "库服务未返回可用结果。",
    incomplete: "器件库分页中断或重复，仅显示已读候选，无法确认唯一匹配。请指定完整型号或立创编号。",
    no_geometry: "未取得完整符号和封装。",
    inconsistent:
      "本次回读无法建立一一对应关系。请核查多单元符号、重复焊盘及库字段；不能据此断定库有错。",
  };
  const guided = !!d.parts.path;
  const list = d.parts.results
    .map((row, index) => {
      const part = row.part,
        ref = row.reference;
      const title = row.block
        ? d.architecture.plan.blocks[row.block - 1].name
        : "整板";
      const risks = [
        row.shared_pads?.length
          ? `同一脚号对应多个焊盘：${row.shared_pads.map((p) => `${p.number} 脚（${p.name}）× ${p.count}`).join("、")}。同号接地焊盘会在生成后逐个检查，其他重号需分开核对。`
          : states[row.status],
        row.units?.length > 1 ? `此符号有 ${row.units.length} 个单元，通用绘图无法逐单元放置。已保留全部引脚供核对。` : null,
        row.controller_match === "family" ? "属于指定系列，请按实际完整料号核对封装、引脚和接口。" : null,
        row.controller_match === "variant"
          ? "与指定主控名称相近，不能仅按前缀认定兼容。"
          : row.controller_match === "different"
            ? "不是指定主控的完整型号，不可用它替换主控。"
            : null,
        ref?.conflict,
        ...(ref?.limits || []),
        ...(ref?.differences || []),
      ].filter(Boolean);
      const variant = ["family", "ambiguous", "incomplete"].includes(row.status)
        ? row.options
            .map((o) =>
              btn(
                "partDialog",
                esc(o.mpn) + " · " + esc(o.code),
                "outline",
                o.code,
              ),
            )
            .join("")
        : "";
      return `<article><small>${esc(title)} · ${guided ? "按测量方式筛选" : d.parts.provider === "manual" ? "手动指定" : "模型提议，待核实"}</small>
      <h4>${esc(part?.mpn || row.mpn)} ${part ? `<span>${esc(part.code)}</span>` : ""}</h4>
      ${part ? `<p>${esc(part.maker)} · ${esc(part.package)}${row.pins ? ` · ${row.pins.length} 脚 / ${row.pad_count} 焊盘` : ""}</p>` : ""}
      ${risks.length ? `<ul class="part-issues">${serialList(risks)}</ul>` : ""}${variant}
      ${
        ref?.pdf
          ? `<p>${esc(ref.facts)}</p><p>${ref.check_adc ? (ref.limits.length ? "单片超限。" : "单片通道数、标称位数与速率未见超限，不代表整板达标。") : ""}抽查 ${ref.compared} 个脚名，${ref.differences.length} 处写法差异。</p>
      <a href="${esc(ref.pdf)}" target="_blank" rel="noopener noreferrer">原厂手册 ↗ · ${esc(ref.location)}</a>`
          : row.status === "observed" && !ref
            ? "<p>脚号与焊盘号一一对应。尚无已核对的原厂资料，不能判断电气适用性。</p>"
            : ""
      }
      ${bindingReport(row, index, guided)}
      ${!guided && d.parts.provider !== "manual" ? `<details><summary>为什么查它 · 模型建议</summary><p>${esc(row.reason)}</p></details>` : ""}
      ${row.pins ? `<details><summary>查看库中 ${row.pins.length} 个引脚</summary><div class="part-pins">${row.pins.map(([n, name]) => `<span>${esc(n)} · ${esc(name)}</span>`).join("")}</div></details>` : ""}
    </article>`;
    })
    .join("");
  return `<section class="parts-sheet"><h3>器件核对 · ${d.parts.results.length} 项</h3>${d.parts.required_controllers ? `<p class="decided">你指定的主控：${d.parts.required_controllers.map(esc).join("、")}。以下只展示查库候选，尚未确认选型。</p>` : ""}<p>${d.parts.suggested > d.parts.results.length ? `模型提议 ${d.parts.suggested} 项，过滤无效项、去重和筛选后查了 ${d.parts.results.length} 项。` : ""}嘉立创库快照 · ${esc(d.parts.run.slice(7, 15))} · ${guided ? "按原厂资料选型" : d.parts.provider === "manual" ? "手动查询" : esc(names[d.parts.provider] || "已移除的模型")}。仅作初筛，不是物料清单。脚名差异可能是别名，需人工确认。</p>${!guided && combinedSelection(d.parts.results) ? btn("wireDialog", "一起试算主控与外设", "primary", "combined") : ""}${list}</section>`;
}

// Execution is a navigation request, never an implicit approval, retry or paid call.
function isExecution(text) {
  return (
    !!env?.execution_pattern &&
    new RegExp(env.execution_pattern, "iu").test(text.replace(/\s+/g, ""))
  );
}
function canBuildInterface(d) {
  return !!(
    d?.delivery?.signals?.length &&
    !d.alignment?.blocked &&
    !d.parts?.path &&
    !d.wiring &&
    !d.io_trial &&
    !d.active_sheet &&
    !current()
  );
}
function deliveryMessage(d) {
  if (d.kind === "product") return d.message;
  if (d.hardware && !d.parts) return d.message;
  if (requiresLayout(d) && !d.alignment?.blocked) return d.design_note || "自购件已单列，可以继续查板上器件。预留位置和模型需单独核对，尚未写入 PCB。";
  if (d.design_note) return plainDesign() && canDesign(d) && !canBuildInterface(d) ? '我保留了你的要求和已查到的资料。' : d.design_note;
  if (plainDesign() && canDesign(d) && !canBuildInterface(d) && !d.parts) return '我会帮你选零件、检查连接，再给你看电路板（PCB）方案。点「开始设计」或回复“开始吧”就行。';
  if (d.auto_study === 'graph') return '已按器件库的真实引脚设计接线，将在新工程中绘制原理图和 PCB。';
  if (readyStudy(d)) return studyIntro(readyStudy(d), d.delivery.copper_layers);
  if (d.intake && !d.continued_intake && selected && env.eda)
    return '已保留你的原话。点「直接按原话设计 PCB」继续选型和接线，也可以先补充条件。';
  if (d.continued_intake)
    return "你的补充已经记下，不用重填。可以直接按原话设计 PCB，或返回上版方案。" + (d.intake.insight || d.intake.why);
  if (d.focus && !canBuildInterface(d) && !d.alignment?.blocked) return `${d.focus.insight || d.focus.why} ${d.focus.ask} 可以直接写标签上的字。`;
  if (d.alignment?.blocked) return d.message;
  if (canBuildInterface(d))
    return (
      (d.delivery.partial_only ? "整机规划失败。仅根据你的原话，" : "") +
      `可以先画 ${d.delivery.signals.length} 路信号缓冲子板，生成可编辑的嘉立创原理图和 PCB。只处理逻辑信号，不含电源转换和负载驱动。点预览或回复“开始吧”查看接线假设。`
    );
  if (canDesign(d) && !d.parts) return '我会按你的用途选器件、查实际引脚并设计接线。点「选型并设计 PCB」或回复“开始吧”即可，下面的细节可以稍后补充。';
  if (d.delivery?.context?.load && d.architecture?.pending.length && !d.parts && !d.io_trial && !d.measurement)
    return d.delivery.context.load + " 可以先核对器件，再预排 PCB 封装。";
  if (
    d.architecture?.pending.length &&
    !d.io_trial &&
    !d.measurement &&
    !d.parts
  )
    return (
      `我把需求拆成了 ${d.architecture.plan.blocks.length} 个功能，先核对：` +
      d.architecture.pending.join("、") +
      "。" +
      (env.eda ? "可以先查器件。" : "") +
      (questionSlots(d).length
        ? "补充仅用于完善方案，不必逐项回答。"
        : "") +
      (d.delivery?.hint ? d.delivery.hint : "")
    );
  return hasGuide(d)
    ? "有些使用条件会改变接线。可逐项回答，也可以直接补充。"
    : d.message;
}
function advanceDraft(text) {
  let reply, next;
  if (draft?.kind === 'product') {
    reply = draft.ticket ? '正在按当前方案生成独立工程，不下单或烧录。' : draft.message;
    if (draft.ticket && allowed('draw')) next = () => start();
  } else if (requiresLayout(draft)) {
    reply = deliveryMessage(draft);
    next = downloadBrief;
  } else if (draft?.study) {
    reply = packageEdition(draft.preflight?.package)
      ? '当前工程已保存在本机。点「新建编辑副本」，保留原件和检查记录。'
      : '当前工程已保存在本机。请先复制完整工程目录，再用嘉立创 EDA 继续编辑。';
  } else if (draft?.delivery?.input_option && readyStudy(draft)?.type === 'placement' && canDesign(draft)) {
    reply = '「预览实体输入电路」只核对输入部分，不是整机设计，不会自动绘图。';
  } else if ((draft?.designIssue || draft?.design_note) && canDesign(draft)) {
    reply = draft.designIssue || draft.design_note;
  } else if (readyStudy(draft)?.type === 'bridge' || (readyStudy(draft) && !canBuildInterface(draft))) {
    reply = '已保留你的要求，下面确认生成范围。';
    next = () => prepareStudy(readyStudy(draft)?.type === "placement" && !!selected);
  } else if (canBuildInterface(draft)) {
    reply = `不再追问。先预览 ${draft.delivery.signals.length} 路控制信号的独立缓冲电路，不含负载驱动和电源转换。${draft.parts ? "整机的查库结果已保留。" : ""}`;
    next = prepareInterface;
  } else if (draft?.alignment?.blocked) {
    reply = "原话和方案仍有出入，不能按错误方案生成。请核对标出的差异。";
  } else if (draft?.state === "confirm") {
    reply = "方案已就绪。请核对后点下方的确认按钮，尚未写入工程。";
  } else if (
    draft?.active_sheet &&
    !draft.placement &&
    !draft.pad_review &&
    !draft.active_sheet.warnings?.length
  ) {
    reply = "可以先核对导入 PCB 副本的范围。";
    next = preparePads;
  } else if (draft?.placement && !draft.fabrication && draft.id) {
    reply = draft.placement.routed
      ? "布线已核对。下一步可在副本中预检制造文件，不上传、不下单。"
      : "布局已核对。先预览布线范围和参数，不修改原版。";
    next = draft.placement.routed ? prepareFab : prepareRoute;
  } else if (draft?.pad_review && draft.id && !draft.placement) {
    const choices = $all("#idea [data-act=prepareLayout]");
    if (choices.length === 1) {
      reply = "先核对已选尺寸和安装条件，确认后才在副本写入布局。";
      next = () => prepareLayout(choices[0].dataset.value);
    } else {
      reply = choices.length
        ? "有不止一份可用的布局记录，请在图纸上选择要用的那一份。"
        : "焊盘已核对。请先确定可用的板面和安装条件，不能跳过布局。";
    }
  } else if (draft?.active_sheet || draft?.placement || current()) {
    reply = "这个版本已经保存。请查看当前检查结果和待办，不会重复生成。";
  } else if (
    draft?.io_trial?.check && $("#next [data-act=prepareSheet]")
  ) {
    reply = "先核对每个按键的用途，不直接绘图。";
    next = prepareSheet;
  } else if (draft?.wiring?.state === "review" && !hasGuide(draft)) {
    reply = "可以先核对要绘制的局部原理图。";
    next = prepareSheet;
  } else if (!draft?.parts && draft?.measurement?.paths.length) {
    reply = "先核对测量部分的接法。";
    next = measureDialog;
  } else if (draft?.io_trial && !draft.io_trial.problems.length) {
    reply = "先用下方按钮核对接法和用途，再确认绘制。";
  } else if (draft?.system_design) {
    reply = draft.message;
    if ($("#next [data-act=prepareSystem]")) next = prepareSystem;
  } else if (canDesign(draft) && !draft.parts) {
    reply = draft.hardware ? '正在核对整机器件和接线，不会写入工程。' : '开始选型、查库和设计接线，随后展示可生成的 PCB 方案。';
    next = designFromOutline;
  } else if (draft?.architecture?.pending.length) {
    const missing = draft.architecture.pending.join("、");
    reply = draft.parts
      ? `已保留 ${draft.parts.results.length} 个查库结果，不再重复查找。${missing}还缺少可绘制的连接关系。正在导出当前方案和器件核对记录，方便继续设计。`
      : `我会保留已确认的条件。${missing}还没有可绘制的连接关系。正在导出当前方案，里面标出了尚未画出的部分。`;
    if (env.eda && draft.parts) {
      reply = '已保留查库记录。可修改后缀或更换器件，继续接线。';
      next = () => partDialog();
    } else next = () => downloadBrief();
  } else if (draft?.intake || (draft?.brief && !draft.architecture && !draft.candidate && !base)) {
    reply = env.eda && selected ? '从已记录的原话开始设计。' : '请先连接模型和嘉立创 EDA，已保留原话。';
    if (env.eda && selected) next = designFromWords;
  } else if (draft?.architecture || awaitingDetail()) {
    reply = "还有会改变接线的条件未明确，请先回答或直接补充。";
  } else {
    reply = "请先输入硬件需求或打开已有的设计草案。";
  }
  turns.push({ text, reply: `<p>${esc(reply)}</p>` });
  renderChat();
  return next?.();
}
async function prepareInterface() {
  if (busy || !canBuildInterface(draft)) return;
  if (words.value.trim())
    return notice(
      "输入框中还有未发送的条件，请先发送或清空，避免按旧方案生成。",
    );
  if (!env.eda) return notice("未找到嘉立创 EDA 专业版 CLI，请先检查设置。");
  const source = draft.save_key || draft.id;
  lock(true);
  try {
    const { ticket, proposal: p } = await call("prepare_interface", { source });
    if (source !== (draft?.save_key || draft?.id)) return;
    dialog(
      "只生成数字信号缓冲子板",
      `<div class="part-form"><p><b>${esc(p.functions[1])} · ${p.parts} 件 · 双层 ${p.board_mm.join(" × ")} mm</b></p>
      <p class="caution">${esc(p.notes[0])}</p>
      <p>以下是建议分组，不是已经确认的接口规格。按每组信号各自独立、互不共用来画：</p>
      <ol>${serialList(p.details)}</ol>
      <ul>${serialList(p.notes.slice(1))}</ul>
      <p>确认后在独立工程绘制原理图，调用嘉立创 EDA 转板、布线并重开核对。不会改原工程或下单。</p>
      <button type="button" class="primary" id="buildInterface">接受试验假设，仅生成子板</button> ${btn("close", "返回方案", "outline")}</div>`,
      "pad-confirm",
    );
    $("#buildInterface").onclick = async () => {
      if (busy || !modal.open || source !== (draft?.save_key || draft?.id))
        return;
      modal.close();
      lock(true);
      try {
        await watch(await call("start", { ticket }));
      } catch (e) {
        notice(e.message + " 请先检查本地版本，勿重复提交。");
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
async function resumeIdea(keepInput = false) {
  const study = draft?.study && draft.id;
  const edit = words.value;
  if (busy || (!study && (!viewed?.can_resume || !base))) return;
  if (words.value.trim() && !keepInput) return notice("请先发送或清空输入框的文字。");
  lock(true);
  try {
    const idea = await call("resume_idea", {
      name: study || base,
      expected_version: study ? draft.version : viewed.version,
    });
    await openVersion(null);
    if (keepInput) words.value = edit;
    draft = { ...idea, text: idea.description };
    turns = [
      {
        text: draft.text,
        reply: study ? '<p>已恢复设计方案和原始要求。已有 PCB 保留在工程列表。</p>' : idea.delivery?.partial_only
          ? "<p>已恢复原始需求，整机尚未规划。子板单独保留。</p>"
          : "<p>已恢复整机方案和之前的补充。子板单独保留，不会改动或再次生成。</p>",
      },
    ];
    renderFrame();
    showCanvas();
    renderChat();
    return true;
  } finally {
    lock(false);
  }
}
