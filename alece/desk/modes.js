"use strict";
// Explanations are derived from the actual projection, not additional model calls.
function lesson(d) {
  const p = d.proposal,
    a = d.analysis;
  let title = "从使用效果倒推",
    steps = [];
  if (d.architecture) {
    const { blocks, checks } = d.architecture.plan;
    title = `读懂这 ${blocks.length} 个功能模块`;
    steps = blocks
      .slice(0, 3)
      .map((b) => `${b.name}：输入是“${b.incoming}”，输出是“${b.outgoing}”。`);
    steps.push(`验收就是检查结果是否符合预期。例如：${checks[0]}`);
  } else if (p) {
    title = "跟着信号读图";
    if (a) {
      const [net, ends] = Object.entries(a.nets)[0];
      steps.push(
        `同名网络表示电气相连。${net} 把 ${ends.join("、")} 连在一起；小数点后是脚号。`,
      );
      const example = [...a.points, ...(a.chords || [])].find(
        (r, i) => i > 0 && r.slice(1).some((v, k) => v !== a.points[0][k + 1]),
      );
      if (example)
        steps.push(
          `${example[0]} 时，${a.outputs.map((n, i) => `${n} 从 ${a.points[0][i + 1]} V 变为 ${example[i + 1]} V`).join("，")}。这是理想直流试算，不是实测。`,
        );
    } else if (d.kind === "chain") {
      steps.push(`信号按 ${p.functions.join(" → ")} 的顺序通过各级。`);
      if (p.functions.includes("分压"))
        steps.push(
          "只看这一对等值电阻，空载分压比为 10 ÷ (10 + 10) = 1/2。接入后级后可能改变。",
        );
      if (p.functions.includes("低通"))
        steps.push(
          "单独的 1 kΩ 与 100 nF 滤波级，截止频率 1/(2πRC) ≈ 1.59 kHz。它不是整条信号链的实测带宽。",
        );
      if (p.functions.includes("高通"))
        steps.push(
          "单独的 100 nF 与 10 kΩ 高通级，截止频率 1/(2πRC) ≈ 159 Hz。整板频响还要考虑级间影响。",
        );
    } else if (d.kind === "keys")
      steps.push(
        `看第一路：${p.details[0]}。SW 表示开关，J 表示连接器。`,
        "按下时输出接近地电位，这叫低电平有效。主控读到它以后，还需要固件把这个动作变成快捷键。",
      );
    else if (d.kind === "bus")
      steps.push(
        `从第一个外设开始：${p.details[0]}。`,
        "I²C 总线让多个外设共用两条线。SCL 负责节拍，SDA 传数据。地址就像门牌号，重复时主控可能分不清它们。",
      );
    else if (p.allocated_ma != null)
      steps.push(
        `供电上限按 ${p.limit_ma} mA 设计，预留 ${p.allocated_ma} mA，相差 ${p.limit_ma - p.allocated_ma} mA。这是预算，不是实测余量。`,
      );
    steps.push(
      `${p.board_mm.join(" × ")} mm，${p.parts} 件元件。${p.layers} 层指 PCB 内外有 ${p.layers} 层铜，不是 ${p.layers} 块板。`,
    );
    if (d.board)
      steps.push(
        `DRC 即设计规则检查。本版 ${d.board.checks.drc} 条，剩余飞线 ${d.board.checks.ratlines} 条。飞线表示还需要接通的连接，全部接通也不代表实物就能工作。`,
      );
  } else if (d.brief)
    steps.push(
      "把想法分成触发条件、要做的动作和可观察的结果。",
      ...(d.architecture ? openQuestions(d) : d.brief.questions).slice(0, 1).map((q) => `先试着回答：${q}`),
    );
  if (!steps.length) return "";
  return `<section class="mode-sheet lesson"><strong>${ic("learn")}${title}</strong><ol>${serialList(steps)}</ol>${d.board ? btn("tab", "对照原理图" + ic("arrow"), "link", "schematic") : ""}</section>`;
}
function modeSheet(d) {
  if (!d || (d.alignment?.blocked && workMode !== "super")) return "";
  if (workMode === "teach") return lesson(d);
  if (workMode === "standard")
    return d.board?.checks && allowed("step")
      ? btn("boardStep", ic("cube") + tr("导出板框 STEP", "Export board STEP"), "link")
      : "";
  const p = d.proposal,
    c = d.board?.checks,
    r = d.run,
    list = [];
  if (r?.hardware_reuse) list.push(r.hardware_reuse);
  if (r?.corrections.length)
    list.push(r.corrections[0].startsWith('规划格式有误') ? r.corrections[0]+'。' : `已按原话重新规划一次：${r.corrections.join("、")}。`);
  if (workMode === "super" && !d.board) {
    if (d.state === "confirm")
      list.push(
        env.eda ? "预览检查通过，尚未写入。"
          : "预览检查通过。未找到 EDA，已暂停绘图。",
      );
    else if (d.alignment?.blocked)
      list.push("原意仍有偏差，已停止，不会绘图。");
    else if (d.delivery?.study || d.study)
      list.push(d.study ? '已独立重开工程。' : '可新建本地工程。');
    else if (questionSlots(d).length || d.question)
      list.push("等待关键条件，未代替你回答。");
    else if (d.state === "concept" && d.provider)
      list.push("方案已保存到本轮对话，可继续核对器件。");
  }
  if (p?.board_mm)
    list.push(
      `${p.board_mm.join(" × ")} mm / ${p.layers} 层 / ${p.parts} 件元件`,
    );
  if (c)
    list.push(
      `DRC ${c.drc} · 飞线 ${c.ratlines} · 网络 ${c.nets} · 过孔 ${c.vias}`,
    );
  if (c && workMode === "pro")
    list.push(`板框基准：左下角，安装孔 ${d.board.holes.length} 个。`);
  if (workMode === "pro" && d.architecture) {
    const a = d.architecture;
    list.push(
      `系统分解 ${a.plan.blocks.length} 项 · 待定 ${questionSlots(d).length} 项 · 待核对 ${a.pending.length} 项`,
    );
  }
  if (r?.calls.some(row => row.stage === "wiring_requirements"))
    list.push(d.state === "confirm" ? "已独立提取线束要求，按排针脚号与实际开关位号核对。" : "已调用线束要求复核，方案仍待确认。");
  if (r?.calls.length) {
    const total = (k) =>
      r.calls.some((row) => row[k] == null)
        ? "未知"
        : r.calls.reduce((s, row) => s + row[k], 0).toLocaleString();
    list.push(
      `模型 ${r.calls.length} 次 · Token 输入 ${total("input_tokens")} / 输出 ${total("output_tokens")}`,
    );
  }
  if (!list.length) return "";
  return `<section class="mode-sheet"><strong>${ic(styles[workMode].icon)}${workMode === "pro" ? "工程参数" : "执行记录"}</strong>${list.map((x) => `<p>${esc(x)}</p>`).join("")}${c && allowed("step") ? btn("boardStep", ic("cube") + "导出板框 STEP", "link") : ""}</section>`;
}
function boardStep() {
  if (!current() || !allowed("step")) return;
  const p = viewed.proposal;
  dialog(
    "FreeCAD · 板框 STEP",
    `<p>矩形板框 ${p.board_mm.join(" × ")} mm · ${viewed.board.holes.length} 个安装孔</p>
  <p class="sub">按已核对的板框尺寸和安装孔生成机械占位体。厚度是你指定的假设，不包含元件、铜、焊盘孔或插拔空间。</p>
  <label>假设板厚 <select id="stepThickness">${env.thicknesses.map((t) => `<option value="${t}" ${t === 1.6 ? "selected" : ""}>${t} mm</option>`).join("")}</select></label>
  <div id="stepResult" role="status"></div>
  ${env.freecad ? `<div class="actions">${btn("exportStep", "运行 FreeCAD 并回读", "primary")}<small>本机运行 · 不修改电路板</small></div>` : "<p class='caution'>未找到 FreeCAD，请在设置的「本机工具」中选择程序。</p>"}`,
  );
}
async function exportStep() {
  const out = $("#stepResult"),
    t = $("#stepThickness"),
    button = $("[data-act=exportStep]");
  t.disabled = button.disabled = true;
  out.textContent = "正在生成并重新读取 STEP 实体…";
  try {
    const data = await call("board_step", {
      work_mode: modeId,
      name: base,
      expected_version: viewed.version,
      thickness: Number(t.value),
    });
    if (!modal.open || !out.isConnected) return;
    out.innerHTML = `<p>FreeCAD ${esc(data.version)} 回读通过 · 1 个实体<br>${data.size_mm.map(Number).join(" × ")} mm · ${data.holes_mm.length} 孔 · ${Number(data.volume)} mm³</p>`;
    const bytes = Uint8Array.from(atob(data.step), (c) => c.charCodeAt(0));
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([bytes], { type: "model/step" }));
    link.download = `ALECE-${base}-${t.value}mm.step`;
    link.textContent = "保存 STEP 文件";
    out.append(link);
    modal.addEventListener("close", () => URL.revokeObjectURL(link.href), {
      once: true,
    });
    button.hidden = true;
  } catch (e) {
    out.textContent = e.message;
    t.disabled = button.disabled = false;
  }
}
function syncPermit() {
  const hidden =
    !allowed("auto") ||
    !env.eda ||
    !selected ||
    !!base ||
    !!draft ||
    building;
  $("#autoPermit").hidden = hidden;
  if (hidden) $("#autoDraw").checked = false;
  const message = !selected
    ? current()
      ? "执行工程查询，或前往设置选择设计模型（Enter）"
      : "前往设置选择模型，保留输入（Enter）"
    : $("#autoDraw").checked
      ? "发送并授权自动生成新副本（Enter）"
      : "发送并预览方案（Enter）";
  const send = $(".send");
  const shortcut = env.settings.options.general.send === "ctrl" ? "Ctrl + Enter" : "Enter";
  send.title = tr(message.replace("Enter", shortcut), `${selected ? "Send" : "Choose a model"} (${shortcut})`);
  send.setAttribute("aria-label", send.title);
}
let pilotRun = null;
function beginPilot(eligible) {
  const run = {
    task: crypto.randomUUID(),
    auto_draw: eligible && $("#autoDraw").checked && !$("#autoPermit").hidden,
    stopped: false,
    stages: [],
  };
  $("#autoDraw").checked = false;
  syncPermit();
  pilotRun = run;
  $("#next").innerHTML =
    `<div class="pilot"><span role="status"></span>${btn("stopPilot", "停止", "outline")}</div>`;
  return run;
}
function pilotWait(run, seconds) {
  const line = $(".pilot span");
  if (!line || run.stopped) return;
  const stages = {
    hardware_architecture: "比较架构与主控选型",
    interaction_graph: "组合按键、输出和程序",
    system_outline: "核对需求和方案",
    part_queries: "选型并到嘉立创查库",
    wiring_requirements: "提取线束原话和物理脚序",
    system_bom: "核对整机物料",
    pin_allocation: "分配主控引脚资源",
    system_wiring: "设计整机接线",
    system_review: "独立复核整机网表",
    native_graph: "设计并核对真实引脚连接",
    circuit_plan: "合成并试算接线",
    circuit_review: "独立复核接线",
    hardware_brief: "核对工程规格",
    station_intent: "核对工程变更",
  };
  line.textContent = `${stages[run.stages.at(-1)] || "分析需求"} · ${seconds} 秒 · 请求 ${run.stages.length}/${localModel() ? 7 : 5}`;
  if (seconds > 0 && !run.polling) {
    run.polling = true;
    call("pilot", { task: run.task })
      .then((data) => {
        if (data.stages) run.stages = data.stages;
      })
      .catch(() => {})
      .finally(() => (run.polling = false));
  }
}
function stopPilot() {
  const run = pilotRun;
  if (!run || run.stopped) return;
  run.stopped = true;
  if (run.finish) {
    run.finish();
    return;
  }
  $(".pilot span").textContent =
    "已取消后续步骤，等待在途请求结束。已发送的请求可能计费。";
  $("[data-act=stopPilot]").disabled = true;
  call("pilot", { task: run.task, stop: true }).catch(() =>
    notice("未能确认模型停止状态。本窗口不会提交绘图。"),
  );
}
async function autoStart(run) {
  if (
    !run.auto_draw ||
    run.stopped ||
    !draft?.auto_draw ||
    !env.eda ||
    !draft.ticket ||
    base ||
    (draft.state !== "confirm" && !(draft.state === 'concept' && ['bridge','graph'].includes(draft.auto_study)))
  )
    return;
  renderFrame();
  showCanvas();
  renderChat();
  lock(true);
  $("#next").innerHTML =
    modeSheet(draft) +
    `<div class="pilot"><span role="status"></span>${btn("stopPilot", "停止自动绘图", "outline")}</div>`;
  $("#log").scrollTop = $("#log").scrollHeight;
  let left = 5;
  await new Promise((resolve) => {
    const update = () => {
      if (!left) return run.finish();
      $(".pilot span").textContent =
        `方案已就绪，${left--} 秒后提交新副本。提交后不能中断保存。`;
    };
    const interval = setInterval(update, 1000);
    run.finish = () => {
      clearInterval(interval);
      resolve();
    };
    update();
  });
  if (run.stopped) {
    draft.auto_draw = false;
    delete draft.auto_study;
    try {
      const replacement = await call("cancel_draw", { ticket: draft.ticket });
      draft.ticket = replacement.ticket;
      turns.push({
        reply: "<p>已停止自动绘图。方案仍可检查，未提交工程。</p>",
      });
    } catch {
      words.value = draft.text;
      draft = null;
      turns.push({
        reply: "<p>已停止自动绘图，未提交工程。请重新预览后再确认。</p>",
      });
    }
    return;
  }
  pilotRun = null;
  await start(true);
  return true;
}
