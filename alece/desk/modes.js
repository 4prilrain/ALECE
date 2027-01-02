"use strict";
function startSheet() {
  const style = styleFor(workMode);
  const pro = workMode === "pro", tuning = workMode === "tune";
  const heading = tuning ? tr("修改已有设计", "Edit a design") : tr("新建设计", "New design");
  const prompts = {
    standard: tr(
      [["想做什么", "希望它在什么情况下做什么？"], ["手头的模块", "已经有主控板、屏幕或传感器吗？"], ["底板要求", "怎么供电，装在哪里，需要留哪些接口？"]],
      [["Goal", "What should it do, and when?"], ["Modules", "Any boards, displays or sensors on hand?"], ["Carrier board", "How will it get power, connect and fit?"]],
    ),
    pro: tr(
      [["系统架构", "主控、存储、时钟、电源域和接口速率"], ["叠层与布线", "参考面、回流路径、阻抗和等长约束"], ["制造与验证", "板框、工艺限制和验收条件"]],
      [["Architecture", "Controller, memory, clocks, rails and interface rates"], ["Stackup", "Reference planes, return paths, impedance and length matching"], ["Verification", "Outline, fabrication limits and acceptance criteria"]],
    ),
    tune: tr(
      [["原版", "选择本地版本，或先描述现有电路。"], ["改动", "要增减哪个模块，或调整哪条连接？"], ["保留", "哪些接口、尺寸或功能必须保持不变？"]],
      [["Original", "Open a local version or describe the existing circuit."], ["Change", "Which module or connection should change?"], ["Keep", "What must stay the same?"]],
    ),
    super: tr(
      [["用途", "你想实现什么效果？"], ["场景", "在哪里、由谁使用？"], ["限制", "有哪些一定要保留或避免的事？"]],
      [["Purpose", "What should it do?"], ["Context", "Who will use it and where?"], ["Constraints", "What must it include or avoid?"]],
    ),
  }[workMode];
  const layerPicker = pro ? `<div class="layer-picker" role="group" aria-label="${tr("目标铜层数", "Target copper layers")}">
    <b>${tr("指定层数", "Layers")}</b>
    ${btn("targetLayers", tr("模型选择", "Let the model choose"), "outline", "auto")}
    ${[2, 4, 6, 8].map(n => btn("targetLayers", n + tr(" 层", " layers"), "outline", n)).join("")}
    <small>${tr("默认由模型根据电路需求选择，点击层数可指定。", "The model chooses unless you specify a layer count.")}</small></div>` : "";
  const versions = tuning ? env.items : [];
  const recent = versions.length ? `<div class="folio">${tr("最近的本地版本", "Recent versions")}</div>
    <div class="routes">${versions.map(it => btn("open",
      `${ic("branch")}<span><b>${esc(it.label)}</b><em>${esc(projectNames[it.kind] || "")} · ${identify(it.id)}</em></span>${ic("arrow")}`, "route", it.id)).join("")}</div>` : "";
  const cta = tuning ? tr("描述原板和改动", "Describe a change") : pro ? tr("填写设计约束", "Specify constraints") : tr("写下我的想法", "Write my idea");
  const note = tuning
    ? tr("打开本地版本会重新核对工程。只描述电路时，无法核实原版的实际接线。", "Opening a version rechecks its records. A description alone cannot verify the original wiring.")
    : allowed("auto")
      ? tr("只向所选模型发送需求。自动绘制需要本次授权，关键条件缺失时暂停。", "Automatic drawing requires a one-time opt-in. Missing key details pause the process.")
      : tr("点发送才会请求模型。绘图前会显示可生成的范围，请核对后确认。", "Only Send contacts a model. Review the proposed scope before confirming a drawing.");
  return `<section class="start-sheet"><div class="folio">${ic(style.icon)} ${heading}</div>
    <h2>${style.heading}</h2><p>${style.lead}</p>${layerPicker}
    <div class="synthesis">
      ${!selected ? btn("settings", ic("settings") + tr("设置模型连接", "Connect model"), "primary") : ""}
      ${btn("compose", ic("pen") + cta, selected ? "primary" : "outline")}</div>
    ${recent || `<div class="folio">${tr(pro ? "可按以下项目补充约束" : tuning ? "还没有本地版本，可以先描述原板" : "按自己的方式描述，不必先选器件", pro ? "Include relevant constraints" : tuning ? "No local versions yet. Describe your board first." : "Use your own words. No parts list needed.")}</div>
    <div class="routes">${prompts.map(([kind,hint], i) => btn("compose", `<small>0${i+1}</small><span><b>${kind}</b><em>${hint}</em></span>${ic("pen")}`, "route")).join("")}</div>`}
    <p class="sheet-note">${note}</p></section>`;
}

function tuneExample(d) {
  if (d.kind === "keys") return "把第一个按键和第二个按键对调";
  if (d.kind === "bus") return d.proposal.functions.length === 3
    ? "去掉光照传感器"
    : "把第一个外设和第二个外设对调";
  if (d.kind === "chain") return d.proposal.functions[0] === "低通"
    ? "把第一级换成高通" : "把第一级换成低通";
  if (!moduleType(d)) return d.proposal.features.serial ? "去掉调试串口" : "增加调试串口";
  return "";
}

function draftChanges(before, after) {
  const describe = b => [b.name, b.incoming, b.outgoing].join(" · ");
  const removed = before.blocks.map(describe), added = [];
  for (const block of after.blocks.map(describe)) {
    const i = removed.indexOf(block);
    if (i === -1) added.push(block);
    else removed.splice(i, 1);
  }
  if (!removed.length && !added.length)
    return "<p>" + tr("草案的功能和接口描述未变。", "Functional blocks and interfaces are unchanged.") + "</p>";
  const group = (label, entries) => entries.length
    ? "<p>" + label + "</p><ul>" + serialList(entries) + "</ul>" : "";
  return "<details><summary>" + tr("对照上版草案", "Compare with previous draft") + "</summary>" +
    group(tr("上版", "Before"), removed) + group(tr("本版", "After"), added) + "</details>";
}

function tuneSheet(d) {
  if (d.board && draft) return "";
  let title = tr("微调当前版本", "Edit this version"), body;
  if (d.board) {
    const example = tuneExample(d);
    body = `<p>${d.can_resume
      ? tr("发送改动时会恢复整机方案，保留当前子板。", "Sending an edit resumes the system design and preserves this sub-board.")
      : tr("说出改动，先对照原版核对差异。", "Describe the change and compare it with the original.")}</p>`;
    if (example) body += btn("tuneExample", ic("pen") + esc(example), "link", example);
  } else if (d.study) {
    const first = d.editable_refs?.[0];
    const example = first && `把 ${first} 向右移动 1 mm`;
    body = first
      ? '<p>'+tr("按位号移动、旋转器件，或指定新的层数。确认后另建副本。调整功能或接线请先回到设计方案。", "Move or rotate a part, or change the layer count. Confirm to create a copy. Return to the brief for wiring changes.")+'</p>' +
        '<p>'+esc(d.editable_refs.join(" · "))+'</p>'+btn("tuneExample", ic("pen")+esc(example), "link", example)
      : tr("专用布局无法直接移动。可回到设计方案，保留原 PCB 重新规划。","This fixed layout can be replanned from the original brief.");
  } else if (d.state === "confirm" && d.previous && current()) {
    title = tr("改动预览", "Change preview");
    const before = viewed.proposal.details, after = d.proposal.details;
    const differences = Array.from({length: Math.max(before.length, after.length)}, (_, i) =>
      before[i] === after[i] ? "" : `<li>${esc(before[i] || "—")} → ${esc(after[i] || "—")}</li>`).join("");
    const dims = p => p.board_mm.join(" × ") + " mm";
    body = `<ol>${differences}</ol><p>${tr("板框", "Outline")} · ${dims(viewed.proposal)} → ${dims(d.proposal)}</p>`;
  } else if (d.architecture || (d.state === "confirm" && !base)) {
    title = tr("修改设计草案", "Revise the draft");
    const turns = (d.text || d.description || "").split("；补充：");
    body = turns.length > 1
      ? `<p>${tr("本次补充", "Latest change")} · ${esc(turns.at(-1))}</p>`
      : tr("请核对要保留的功能和接口。只有打开原工程才能对照实际接线。", "Check which functions and interfaces to keep. Open the original project to compare its wiring.");
    if (d.originalPlan && d.architecture) body += draftChanges(d.originalPlan, d.architecture.plan);
  } else return "";
  return `<section class="mode-sheet tune"><strong>${ic("tune")}${title}</strong>${body}</section>`;
}
function modeSheet(d) {
  if (!d || (d.alignment?.blocked && workMode !== "super")) return "";
  if (workMode === "tune") return tuneSheet(d);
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
    if (d.delivery?.copper_layers)
      list.push(tr(`目标 PCB · ${d.delivery.copper_layers} 层，待核对叠层和布线约束`, `Target PCB · ${d.delivery.copper_layers} layers, pending stackup and routing review`));
    else if (!d.hardware && !d.measurement && !d.io_trial && !d.wiring && d.delivery?.study?.type !== "bridge")
      list.push(tr("没有指定层数。模型会结合实际器件和接线提出建议。", "The model will propose a layer count based on the components and connections."));
    list.push(
      `系统分解 ${a.plan.blocks.length} 项 · 待定 ${questionSlots(d).length} 项 · 待核对 ${a.pending.length} 项`,
    );
  }
  if (r?.calls.some(row => row.stage === "wiring_requirements"))
    list.push(d.state === "confirm" ? "已独立提取线束要求，按排针脚号与实际开关位号核对。" : "已调用线束要求复核，方案仍待确认。");
  if (d.study?.layers)
    list.push(tr(`独立重开 · ${d.study.layers} 个铜层`, `Reopened · ${d.study.layers} copper layers`));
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
  <label>假设板厚（mm）<input type="number" required min="0" step="any" value="1.6" id="stepThickness" list="suggestedThickness"></label>
  <datalist id="suggestedThickness">${env.thicknesses.map((t) => `<option value="${Number(t)}"></option>`).join("")}</datalist>
  <div id="stepResult" role="status"></div>
  ${env.freecad ? `<div class="actions">${btn("exportStep", "运行 FreeCAD 并回读", "primary")}<small>本机运行 · 不修改电路板</small></div>` : "<p class='caution'>未找到 FreeCAD，请在设置的「本机工具」中选择程序。</p>"}`,
  );
}
async function exportStep() {
  const out = $("#stepResult"),
    t = $("#stepThickness"),
    button = $("[data-act=exportStep]");
  if (!t.reportValidity() || !(Number(t.value) > 0)) {
    out.textContent = "请填写大于零的板厚（mm）。";
    return;
  }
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
