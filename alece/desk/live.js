"use strict";
// Keep project submission, drawing controls and advisory questions independent.
let drawing = null;
function labelLiveDesk() {
  const compact = document.body.classList.contains("chat-only");
  const button = $("#chatOnly");
  button.setAttribute("aria-pressed", String(compact));
  button.querySelector("span").textContent = compact ? tr("工作台", "Workbench") : tr("只看对话", "Chat only");
  button.title = compact ? tr("返回完整工作台", "Restore workbench") : tr("切换到对话小窗", "Show only the chat");
  button.setAttribute("aria-label", button.querySelector("span").textContent);
  button.querySelector("use").setAttribute("href", compact ? "#panel" : "#conversation");
  $(".live-choice span").textContent = tr("实时绘图", "Live drawing");
  $(".live-choice").title = tr("绘图时打开可见的 LCEDA 窗口，支持接管和改动复核", "Watch drawing in LCEDA, take over and review edits");
  $("#liveWords").placeholder = tr("问进度，或说“我来接管”", "Ask a question or type “pause”");
  $("#livePrivacy").textContent = tr("仅问题和绘图阶段发给模型", "Only questions and drawing phase go to the model");
}

async function compactChat(enable) {
  const button = $("#chatOnly");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const frame = window.pywebview?.api?.frame;
    if (frame) await frame(enable ? "compact" : "workbench");
    showAgent();
    document.body.classList.remove("drawer");
    document.body.classList.toggle("chat-only", enable);
    sessionStorage.setItem("chat-only", enable ? "1" : "0");
    panels();
    labelLiveDesk();
    $("#log").scrollTop = $("#log").scrollHeight;
  } catch {
    notice(tr("窗口暂时无法调整，保留当前视图。", "Could not resize this window."));
  } finally { button.disabled = false; }
}

function liveReport(report) {
  if (!report) return "";
  const summary = report.count
    ? tr(`读到 ${report.count} 项改动`, `${report.count} changes detected`)
    : tr("未发现可识别的改动", "No tracked changes detected");
  const overflow = report.count - report.changes.length;
  return `<section class="edit-report"><h3>${summary}</h3>` +
    (report.count ? "<ul>" + report.changes.map(x=>"<li>"+esc(x)+"</li>").join("") + "</ul>" : "") +
    (overflow>0 ? `<p>另有 ${overflow} 项，请在 LCEDA 复查。</p>` : "") +
    report.advice.map(x=>"<p>"+esc(x)+"</p>").join("") +
    (!report.resumable ? "<p class='caution'>旧计划不能安全续画。可撤销冲突改动后重新读取，或保留窗口结束。</p>" : "") +
    "</section>";
}

function liveStatus(state) {
  const phases = {
    starting:tr("准备打开 LCEDA","Opening LCEDA"),
    drawing:tr("正在绘图","Drawing"),
    pausing:tr("等待停笔","Pausing"),
    paused:tr("已暂停，可以编辑","Paused. You can edit"),
    reading:tr("正在读取改动","Reading edits"),
    review:tr("保持暂停，请核对","Paused for review"),
    resuming:tr("正在复查，再继续","Checking before resuming"),
    stopping:tr("正在交还窗口","Releasing window"),
    ready:tr("绘图阶段结束","Drawing stage finished"),
    closing:tr("关闭前复查","Checking for edits"),
    approved:tr("准备复核","Preparing review"),
    verifying:tr("独立重开复核","Checking in a separate session"),
  };
  const help = {
    starting:"确认窗口打开后，可随时请求接管。",
    drawing:"可直接选中图元或点「接管」。请等到显示已暂停后再编辑。",
    pausing:"请稍候，LCEDA 正在完成当前操作。自动布线可能需要更久。",
    paused:"在 LCEDA 完成编辑，结束拖动或布线工具，再点「读取改动」。",
    reading:"正在逐页检查，请暂时不要操作 LCEDA。",
    review:state.review?.resumable ? "继续前会再次读取，保留已确认的位置。" : "原计划已暂停，你的编辑会留在 LCEDA 中。",
    resuming:"请勿编辑，若工程再次变化将保持暂停。",
    stopping:"请等待操作结束，再到 LCEDA 保存改动。",
    ready:"独立复核需要关闭当前绘图窗口。也可以保留窗口自行编辑，本次不签发复核结果。",
    closing:"正在再次检查所有图页。检测到新改动时会保留窗口。",
    approved:"请勿编辑，正在释放绘图窗口。",
    verifying:"正在核对已保存的版本。复核完成前请勿编辑。",
  };
  return {title:phases[state.phase] || state.label, hint:help[state.phase] || ""};
}

function updateDrawing(state, job) {
  if (!drawing || state.revision < drawing.state.revision) return;
  const previous = drawing.state;
  drawing.state = state;
  const {title,hint} = liveStatus(state);
  const monitor = $("#drawingStatus");
  if (monitor) {
    if (job) $("#drawingTask").textContent = job.message;
    monitor.dataset.phase = state.phase;
    $("#drawingHeadline").textContent = title;
    $("#drawingOperation").textContent = state.label;
    $("#drawingAdvice").textContent = state.reason || hint;
  }
  const chip = $("#liveState");
  chip.dataset.phase = state.phase;
  chip.innerHTML = `<div><strong>${esc(title)}</strong><span>LCEDA</span></div><p>${esc(state.label)}</p>`;
  if (previous.revision === state.revision && drawing.rendered) return;
  drawing.rendered = true;
  drawing.confirmStop = 0;
  const choices = [];
  const option = (op,text,primary=false) =>
    choices.push(`<button type="button" data-live="${op}" class="${primary ? "primary":"outline"}">${text}</button>`);
  if (state.phase==="ready") option("close",tr("关闭窗口并复核","Close and verify"),true);
  if (["starting","drawing","ready"].includes(state.phase)) option("pause",tr("接管","Take over"),true);
  if (state.phase === "paused") option("scan",tr("读取改动","Read edits"),true);
  if (state.phase === "review") {
    if (state.review?.resumable) option("resume",state.review.count ? tr("接受改动并继续","Accept and resume") : tr("继续绘图","Resume"),true);
    option("scan",tr("重新读取","Read again"));
  }
  if (!["stopping","closing","approved","verifying","stopped","finished"].includes(state.phase))
    option("stop",tr("结束并保留窗口","End and keep window"));
  $("#liveActions").innerHTML = choices.join("");
  if (state.phase==="review") drawing.report = liveReport(state.review);
  if (state.phase==="drawing" && previous.phase!=="drawing") drawing.report = "";
  $("#liveReview").innerHTML = (state.reason ? `<p>${esc(state.reason)}</p>` : "") +
    (state.phase==="review" ? drawing.report : "") + `<p class="live-help">${esc(hint)}</p>`;
  $("#log").scrollTop = $("#log").scrollHeight;
}

function beginDrawing(job) {
  if (!job.live) return;
  drawing = {id:job.id, state:job.live, messages:[], pending:false, report:"", rendered:false};
  $("#liveDrawing").disabled = true;
  $("#liveDesk").hidden = false;
  $("#log").setAttribute("aria-busy","false");
  $("#next").innerHTML = '<div id="liveMessages"></div><div id="liveReview"></div>';
  if (!base) {
    $("#canvas").innerHTML =
      '<section id="drawingStatus"><div class="live-kicker">'+ic("board")+' LCEDA <span>· '+tr("实时绘图","Live drawing")+'</span></div>'+
      '<h2 id="drawingHeadline"></h2><p id="drawingOperation"></p>'+
      '<p id="drawingAdvice"></p><details><summary>'+tr("本次任务","Current task")+
      '</summary><p id="drawingTask"></p><p>'+esc(job.description)+'</p></details>'+
      '<button id="viewLCEDA" class="outline" type="button">'+ic("conversation")+
      tr("收起工作台，只看对话","Switch to chat only")+'</button></section>';
    $("#viewLCEDA").onclick=()=>compactChat(true);
  }
  updateDrawing(job.live, job);
}

async function controlDrawing(action) {
  const session = drawing;
  if (!session || session.pending) return;
  if (action==="stop" && !session.confirmStop) {
    $("#liveActions").innerHTML =
      `<button type="button" class="primary" data-live="stop">${tr("确认结束绘图","Confirm end")}</button>`+
      `<button type="button" class="outline" data-live="back">${tr("返回","Back")}</button>`;
    session.confirmStop = session.state.revision+1;
    return;
  }
  if (action==="back" || (action==="stop" && session.confirmStop!==session.state.revision+1)) {
    session.confirmStop = 0;
    session.rendered = false;
    return updateDrawing(session.state);
  }
  session.pending = true;
  session.confirmStop = 0;
  try {
    const result = await call("drawing_control",{name:session.id,revision:session.state.revision,action});
    if (drawing===session) updateDrawing(result);
  } catch (e) { notice(e.message); }
  finally {
    session.pending=false;
    if (drawing===session && action==="stop" && session.state.phase!=="stopping") {
      session.rendered=false;
      updateDrawing(session.state);
    }
  }
}

async function liveQuestion() {
  const session = drawing;
  const field = $("#liveWords");
  const text = field.value.trim();
  if (!session || !text) return;
  const cmd = text.replace(/[\s。！!？?]+$/g,"");
  if (/^(?:请)?(?:暂停(?:绘图)?|停一下|我来接管|接管|我来画|pause|take over)$/i.test(cmd)) {
    field.value="";
    return controlDrawing("pause");
  }
  if (/^(?:改好了|完成编辑|读取改动|我改完了|read edits|done)$/i.test(cmd)) {
    field.value="";
    return controlDrawing("scan");
  }
  if (session.asking) return;
  let local = "";
  const state = session.state;
  if (/^(?:进度|画到哪了|现在在做什么|status|progress)$/i.test(cmd))
    local = liveStatus(state).title+" · "+state.label;
  if (/^(?:我改了什么|有哪些改动|改了什么|changes)$/i.test(cmd))
    local = state.review ? [...state.review.changes,...state.review.advice].join("；") || "未发现可识别的改动。" : "请先接管，完成编辑后点「读取改动」。";
  if (/^(?:继续|继续绘图|恢复绘图|resume)$/i.test(cmd))
    local = "请先读取改动，核对后用按钮确认继续。";
  if (!local && !selected) return notice("当前未选择模型。仍可问进度，或使用接管按钮。");
  const turn = {text,reply:"<p>正在回答…</p>"};
  session.messages.push(turn);
  field.value="";
  function refreshAnswer() {
    if (drawing===session) {
      $("#liveMessages").innerHTML = session.messages.map(t=>`<section class="turn">${question(t.text)}${agentLabel()}${t.reply}</section>`).join("");
      $("#log").scrollTop = $("#log").scrollHeight;
    } else if (turns.includes(turn)) renderChat();
  }
  session.asking=true;
  refreshAnswer();
  try {
    const answer = local || (await call("drawing_question",{name:session.id,text,provider:selected})).answer;
    turn.reply="<p>"+esc(answer)+"</p>";
  } catch (e) {
    turn.reply='<p class="caution">'+esc(e.message)+"</p>";
  } finally { session.asking=false; refreshAnswer(); }
}

function initLiveDesk() {
  const live = $("#liveDrawing");
  live.checked = sessionStorage.getItem("visible-drawing") !== "0";
  live.onchange = () => sessionStorage.setItem("visible-drawing", live.checked ? "1" : "0");
  $("#chatOnly").onclick = () => compactChat(!document.body.classList.contains("chat-only"));
  if (sessionStorage.getItem("chat-only")==="1") document.body.classList.add("chat-only");
  labelLiveDesk();
  $("#liveActions").onclick = e => {
    const op = e.target.closest("[data-live]")?.dataset.live;
    if (op) controlDrawing(op);
  };
  $("#liveForm").onsubmit = e => { e.preventDefault(); liveQuestion(); };
  $("#liveWords").onkeydown = e => {
    if (e.key==="Enter" && !e.isComposing && !e.shiftKey && !e.altKey && !e.metaKey &&
        e.ctrlKey===(env?.settings.options.general.send==="ctrl")) {
      e.preventDefault();
      liveQuestion();
    }
  };
}
