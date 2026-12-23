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
function studyIntro(s) {
  if (s.type === 'placement' && plainDesign()) return '零件已查好，接下来我会检查它们能否一起工作。';
  return s.type === 'bridge'
    ? s.count + ' 路无感三相驱动，每路独立供电、6 只功率管。' + (s.shared ? '共用调速指令，各自反馈转速。' : '每路单独调速。') + '可以直接生成原理图和 PCB 初版。'
    : '可以让模型按器件库的真实脚号设计接线，也可以先预排封装。';
}
function studyCanvas(d) {
  const s = d.study;
  const info = s.type === 'placement' ? '仅封装摆位' : s.traces+' 段走线 · '+s.vias+' 个过孔 · '+s.ratlines+' 条飞线';
  const routeWarning = s.routing_complete === false ? '<p role="alert">自动布线未确认完整完成。仅供编辑，请检查连接，暂勿打样。</p>' : '';
  const warning = routeWarning + (d.layout_check ? `<p role="status"><strong>${d.layout_check.passed ? "布局核对" : "布局未通过 · 暂勿打样"}</strong> · ${esc(d.layout_check.message)}</p>` : "");
  const issues = routeWarning || d.layout_check?.passed === false || s.drc || s.erc || s.sheet_errors || s.ratlines || s.drc_state !== 'passed';
  if (s.type === 'graph' && plainDesign()) {
    const problems = routeWarning || s.ratlines || s.drc || s.sheet_errors || s.drc_state !== 'passed';
    const outcome = d.layout_check?.passed === false ? '此版本仅供查看，请先修正布局。' : problems ? '还需检查部分连接，暂时不要下单。' : '已保存可编辑的电路板和原理图。' + (s.erc ? '部分连接还需要复核，打样前请先检查。' : '');
    const pages = btn('studyPage','电路板','outline',0)+d.pages.map((_,i)=>btn('studyPage','原理图 '+(i+1),'outline',i+1)).join('');
    return `<div class="report idea native-view" id="idea"><div class="folio">${ic('board')} 嘉立创 EDA / ${s.board_mm.join(' × ')} mm</div><h2>电路板初版</h2><p>${outcome}</p>${warning}${d.usage ? '<p>'+esc(d.usage)+'</p>' : ''}<div class="actions">${pages}</div><div class="native-preview"><img alt="原生工程预览" id="studyPreview" src="${d.layout}"></div><details class="engineering"><summary>查看设计和检查记录</summary><p>${info} · DRC ${esc(s.drc_state)} / ${s.drc} · ERC ${s.erc} · 图框 ${s.sheet_errors}</p><p>${esc((d.open_pins||[]).join('、'))}</p><ul>${serialList(s.notes)}</ul><p>${esc(Object.entries(s.violations).map(([k,v])=>k+' × '+v).join(' · '))}</p></details></div>`;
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

function showStudy(p, source, controls) {
    const plain = p.type === 'graph' && plainDesign();
    const detail = '<ul>'+serialList(p.notes)+'</ul>'+(p.connections?.length ? '<h4>接线记录</h4><ul>'+serialList(p.connections)+'</ul>':'');
    const intro = p.type === 'placement' ? '<p>这一步只预览零件位置，不会接线。</p>' : '<p>将用 '+p.parts+' 个零件绘制一块 '+p.board_mm.join(' × ')+' 毫米的电路板，同时保存原理图。</p>' +
      (p.usage ? '<p>'+esc(p.usage)+'</p>' : '') +
      (p.off_target ? '<p class="caution">计算结果尚未达到目标，不建议制作。</p>' : '');
    dialog(plain && !controls ? '准备好画板了' : p.title, '<div class="part-form">'+intro+(plain && !controls ? '<details><summary>查看设计细节</summary>'+detail+'</details>' : detail)+'<p>新工程会保存在本机，不会覆盖已有文件。</p><button type="button" class="primary" id="buildStudy">'+(p.type==='placement'?'仅生成封装布局':controls?'生成输入电路初版':plain?'生成电路板':'按此方案生成 PCB')+'</button> '+btn('close','返回','outline')+'</div>', 'pad-confirm');
    $('#buildStudy').onclick = async () => {
      if (busy || !modal.open || source !== (draft?.save_key || draft?.id)) return;
      modal.close(); lock(true);
      try { await watch(await call('start', {ticket:p.ticket})); }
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
  const modules = Object.entries(design.external_ports || {}).map(([ref,p]) => `${p.sku} · ${p.lcsc_code ? `立创 ${p.lcsc_code}（库存待核）` : "采购渠道待核"} · ${p.module} → ${ref} (${p.header}) · ${p.nets.join(" / ")} · ${p.note}`);
  const parts = design.assignments?.map(p => `${p.refs.join('、')} · ${p.mpn} · ${p.reason}`) || [];
  const lines = Object.entries(design.signals || {}).map(([pin, value]) => `${pin} → ${value.net} · ${value.role}`);
  const access = Object.entries(design.mechanical || {}).map(([ref, value]) => `${ref} · ${value}`);
  return `<section class="payload"><b>整机设计底稿</b><p>${esc(d.message)}</p>
    ${design.core_review ? `<p>${esc(design.core_review)}</p>` : ''}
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
  const guided =
    hasGuide(d) && !d.parts && !["pro", "teach"].includes(workMode);
  const technical = `${estimate}<ol class="system-flow">${blocks}</ol>`;
  const progress = readyStudy(d) ? studyIntro(readyStudy(d)) : canBuildInterface(d)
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
    return workMode === "teach"
      ? tr("教学模式不运行 FreeCAD。", "FreeCAD is unavailable in Teaching mode.")
      : tr("FreeCAD 已关闭，可在「设置 → 工作模式」中启用。", "Enable FreeCAD in Settings → Work modes.");
  if (!env.freecad)
    return tr("未找到 FreeCAD，请在「设置 → 本机工具」中配置。", "Set the FreeCAD path in Settings → Local tools.");
  return "";
}
function casePreview() {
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
  return `<section><h3>装配与制造复核</h3><p>PCBA：${status(fit.status)} ${fit.expected ? `· 位号匹配 ${Number(fit.matched)}/${Number(fit.expected)}`:''} · Blender：${status(fit.render)}</p>
  <p>Gerbonara：${status(cam.status)} · 程序：${status(a.runtime)}，未烧录</p>
  ${d.panel.audio?'<p class="caution">无源输出接低阻耳机时音量可能不足。先用假负载测试，不要直接佩戴试听。</p>':''}
  ${details.length?`<details><summary>查看 ${details.length} 项复核记录</summary><ul>${details.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>`:''}
  ${d.views?.assembled?image('整机示意 · 缺失或无效的模型未补齐',d.views.assembled)+image('爆炸装配图',d.views.exploded):''}
  ${Object.entries(d.layers||{}).map(([k,url])=>`<details><summary>${esc(names[k]||k)} · ${esc(k)}</summary>${image(k,url)}</details>`).join('')}</section>`;
}
function productCanvas(d) {
  const spec=d.product, p=d.panel;
  if (!spec) return `<div class="report idea"><h2>整机需求还没有全部覆盖</h2><p>${esc(d.text)}</p>${externalView(d)}<p class="caution">${esc(d.message)}</p></div>`;
  const labels={ctrl_c:'复制',ctrl_v:'粘贴',ctrl_z:'撤销',ctrl_s:'保存',kick:'底鼓',snare:'军鼓',hat:'闭镲',open_hat:'开镲',clap:'拍手',tom:'嗵鼓',floor:'落地鼓',crash:'吊镲',click:'节拍',bell:'铃声',increment:'加一',decrement:'减一',reset:'归零'};
  const dial={tempo:'节拍速度，按下开关节拍器',volume:'音量',arrows:'方向键',counter:'计数',none:'无'}[spec.dial];
  const cap=Number(p.cap_mm ?? 16);
  const keys=p.keys.map(k=>`<rect x="${Number(k.x)-cap/2}" y="${Number(k.y)-cap/2}" width="${cap}" height="${cap}" rx="2" fill="#e2eee9"/><text x="${Number(k.x)}" y="${Number(k.y)+1}" text-anchor="middle" font-size="3" fill="#162f35">${esc(labels[k.action] || k.action)}</text>`).join('');
  const display = !p.screen ? '无' : spec.counter ? '计数' : spec.dial === 'tempo' ? '节拍速度' : spec.dial === 'volume' ? '音量' : '按键序号';
  return `<div class="report idea native-view" id="idea"><div class="folio">交互设计 · ${d.audit?'已保存':'待生成'}</div><h2>${esc(d.text)}</h2>${externalView(d)}
  <svg viewBox="0 0 ${Number(p.width)} ${Number(p.height)}" width="100%" role="img" aria-label="面板布局示意"><rect width="100%" height="100%" fill="#244146" rx="4"/><g fill="#fcce8c"><text x="12" y="6" font-size="4">USB</text>${p.audio?'<text x="32" y="6" font-size="4">耳机</text>':''}${p.dial?`<circle cx="${Number(p.dial[0])}" cy="${Number(p.dial[1])}" r="7"/>`:''}${p.screen?`<text x="36" y="57" font-size="5">${spec.dial==='tempo'?Number(spec.tempo)+' BPM':'显示屏'}</text>`:''}</g>${keys}</svg>
  <p>面板示意 · ${Number(p.width)} × ${Number(p.height)} mm 板框 · 键距 ${Number(spec.pitch_mm)} mm · 键面 ${cap} × ${cap} mm</p>
  ${d.case_mm ? `<p>外壳长宽 ${d.case_mm.map(Number).join(' × ')} mm，不含插头和线缆。实际携带空间待确认。</p>` : ''}
  ${hardwareView(d)}<p>${d.hardware ? esc(d.hardware.mpn) : "历史交互方案"}${p.audio?' · 仅有线耳机':''} · 旋钮：${esc(dial)} · 显示：${display}</p>
  <details><summary>查看模型的设计取舍（以面板图为准）</summary><p>${esc(spec.rationale)}</p></details>
  <p>嘉立创 EDA 专业版原生工程 · 独立重开核对引脚与布局后生成对应程序、外壳和装配说明。</p>
  <p>${d.audit ? `原生回读：${Number(d.audit.nets)} 个网络、${Number(d.audit.ratlines)} 条飞线、ERC ${Number(d.audit.erc)}、DRC ${Number(d.audit.drc)}。${esc(d.message)}` : p.mx && !freecadHint() ? "生成时先检查定位板和键帽行程包络；实际自购模型请在生成后匹配。" : casePreview()}</p>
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
  return `<section class="start-sheet"><div class="folio">${ic("pen")} ${tr("新建设计", "New design")}</div>
    <h2>${styleFor(workMode).heading}</h2>
    <p>${["standard", "pro"].includes(workMode) && !allowed("step") ? policyDetail(policy()) : styleFor(workMode).lead}</p>
    <div class="synthesis">${!selected ? btn("settings", ic("settings") + tr("设置模型连接", "Connect model"), "primary") : ""}
    ${btn("compose", ic("pen") + tr("写下我的想法", "Write my idea"), selected ? "primary" : "outline")}</div>
    <div class="folio">${tr("按自己的方式描述，不必先选器件", "Use your own words. No parts list needed.")}</div>
    <div class="routes">${tr([["用途", "你想实现什么效果？"], ["场景", "在哪里、由谁使用？"], ["限制", "有哪些一定要保留或避免的事？"]], [["Purpose", "What should it do?"], ["Context", "Who will use it and where?"], ["Constraints", "What must it include or avoid?"]])
      .map(([kind,hint], i) => btn("compose", `<small>0${i+1}</small><span><b>${kind}</b><em>${hint}</em></span>${ic("pen")}`, "route")).join("")}</div>
    <p class="sheet-note">${document.documentElement.lang === "en" ? (selected ? "Send to preview a design. Drawing requires confirmation." : "Describe what you want to make. Only Send contacts a model.") : !selected ? "可以先写下需求。选好模型后，只有点发送才会开始设计。" : allowed("auto") ? "只向所选模型发送需求。自动绘制需要本次授权，关键条件缺失时暂停。" : "先看使用方案，再判断哪些部分能画。点发送才会请求模型，绘图前会另外确认。"}</p></section>`;
}
function projectNext(d) {
  if (d?.kind === 'product') return '<div class="actions">' + (d.id ? btn('folder','打开工程目录','primary') : d.ticket && allowed('draw') ? `<button class="primary" data-act="start" id="start" ${env.eda?'':'disabled'}>生成整机设计</button>` : '') + btn('edit','编辑需求','outline') + '</div>';
  if (d?.study) return '<div class="actions">'+btn('folder','打开工程目录','primary')+btn('resumeIdea','回到设计方案','outline')+'</div>';
  if (d?.placement) return "";
  if (d?.state === "separate")
    return btn("independent", "带着需求新建", "outline");
  if (d?.state === "concept") {
    if (d.alignment?.blocked)
      return (base ? systemCanvas(d) : "") + correctionActions(d);
    if (requiresLayout(d)) return (base ? systemCanvas(d) : "") +
      `<div class="actions">${d.save_key ? btn("saveBrief", "保存草案", "primary") : ""}${env.eda && allowed("parts") ? btn("partDialog","查找板上器件","outline") : ""}${btn("edit","修改需求","outline")}</div>`;
    if (d.system_design) return '<div class="actions">' + btn('downloadBrief','导出整机底稿','primary') + btn('edit','修改需求','outline') + '</div>';
    if (d.hardware && canDesign(d) && allowed('parts') && allowed('draw')) return '<div class="actions">' + btn('designOutline','开始整机设计','primary') + btn('edit','修改需求','outline') + '</div>';
    const guided = hasGuide(d);
    const study = readyStudy(d);
    const inputs = study?.type === 'placement' && d.delivery.input_option;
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
        (study && !inputs && !issue ? '<details class="engineering"><summary>更多选项</summary>'+btn('designOutline','重新选择零件','link')+btn('prepareStudy','只看零件摆放，不接线','link')+'</details>' : '');
    }
    const trialAction = study ? (study.type === 'placement' && selected ? btn('modelStudy','让模型接线并生成 PCB','primary') : '') + btn('prepareStudy', study.type === 'bridge' ? '生成 PCB 初版' : '预排封装（无接线）', study.type === 'placement' && selected ? 'link' : 'primary') + (canBuildInterface(d) ? btn('prepareInterface','仅预览信号子板','link') : '') : canBuildInterface(d)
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
    (d.previous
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
      : r.kind === "circuit"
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
    ${selected && !prefill ? `<p>向 ${esc(names[selected])} 发送本轮需求和模块，另请求一次型号建议，可能计费。最多查 4 个不同型号，优先有手册记录且覆盖不同功能的候选。</p>${btn("lookupParts", "让模型推荐并查库", "primary", "model")}` : !selected ? "<p>可直接输入型号查库。如需推荐，请先在设置中选择模型。</p>" : ""}
    <details ${prefill || !selected ? "open" : ""}><summary>我有指定的型号或编号</summary>
    <label>手动查库 · 不调用模型<input id="partQuery" maxlength="210" autocomplete="off" value="${esc(prefill)}" placeholder="完整型号或立创编号，最多 4 个，空格隔开"></label>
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
        : `<p>查了 ${total} 个候选，${matched} 个的符号脚号与焊盘号一一对应。请看「器件核对」中的差异和资料。${readyStudy(draft) ? studyIntro(readyStudy(draft)) : canBuildInterface(draft) ? "可以直接预览信号子板，查到的候选保留在整机草案里，不会自动接入子板。" : "保存草案可保留结果，改变设计条件后需重新核对。"}</p>`,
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
        row.controller_match === "variant"
          ? "与指定主控名称相近，不能仅按前缀认定兼容。"
          : row.controller_match === "different"
            ? "不是指定主控的完整型号，不可用它替换主控。"
            : null,
        ref?.conflict,
        ...(ref?.limits || []),
        ...(ref?.differences || []),
      ].filter(Boolean);
      const variant = ["family", "ambiguous"].includes(row.status)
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
  if (readyStudy(d)) return studyIntro(readyStudy(d));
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
      d.architecture.pending.slice(0, 3).join("、") +
      (d.architecture.pending.length > 3 ? "等。" : "。") +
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
    reply = '当前工程已保存在本机。点击「打开工程目录」可用嘉立创 EDA 继续编辑。';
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
  } else if (canDesign(draft) && !draft.parts) {
    reply = draft.hardware ? '正在核对整机器件和接线，不会写入工程。' : '开始选型、查库和设计接线，随后展示可生成的 PCB 方案。';
    next = designFromOutline;
  } else if (draft?.architecture?.pending.length) {
    const missing = draft.architecture.pending.slice(0, 3).join("、");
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
async function resumeIdea() {
  const study = draft?.study && draft.id;
  if (busy || (!study && (!viewed?.can_resume || !base))) return;
  if (words.value.trim()) return notice("请先发送或清空输入框的文字。");
  lock(true);
  try {
    const idea = await call("resume_idea", {
      name: study || base,
      expected_version: study ? draft.version : viewed.version,
    });
    await openVersion(null);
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
  } finally {
    lock(false);
  }
}
