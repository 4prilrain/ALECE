"use strict";

// Keep the full signed question array intact. Only the questionnaire view is filtered.
function questionSlots(d) {
  const slots = d?.delivery?.question_slots ?? d?.architecture?.plan.questions.map((_, i) => i) ?? [];
  if (!['standard','super'].includes(workMode)) return slots;
  // Preserve the original question indices. Unshown engineering choices stay unanswered.
  const technical = /\b(?:CC[12]|DP|DN|GPIO\d*|ERC|DRC|UART\d*|TXD?\d*|RXD?\d*|I2C|SPI|ESD|LDO|MOSFET)\b|单点网络|网表|封装|焊盘|飞线|上拉电阻|下拉电阻|去耦|引脚复用|差分阻抗|走线宽度|订货后缀/i;
  return slots.filter(i => {
    const q = d?.architecture?.plan.questions[i];
    const words = [q?.topic, q?.ask, ...((q?.options || []).flatMap(o => [o.answer,o.why])),d?.brief?.questions?.[i]];
    return !words.some(t => typeof t === 'string' && technical.test(t));
  });
}
function openQuestions(d) {
  return questionSlots(d).map((i) => d.brief.questions[i]);
}

// Proposals stay on the draft, not in #words or in a new project's conversation.
function hasGuide(d) {
  const questions = d?.architecture?.plan.questions;
  return (
    !d?.alignment?.blocked &&
    questionSlots(d).length > 0 &&
    typeof questions[0] === "object"
  );
}

function checkIntent(d) {
  const report = d.alignment;
  if (!report?.rows.length) return "";
  const row = ({ label, quote, state, evidence }) => {
    const result = {
      unsupported: "方案只安排了接线、按键或阻容元件，无法单独完成这项功能。",
      graph: "等生成接线后再核对。",
      missing: `没有明确写出「${esc(label)}」${evidence ? `。方案里写的是：${esc(evidence)}` : ""}`,
      conflict: `方案里却写了：${esc(evidence)}`,
      unclear: `这两处的${esc(label)}数量不同。请告诉我最终数量，例如“改成三${["输入", "输出"].includes(label) ? "路" : "个"}${esc(label)}”。`,
      found: `方案中提到：${esc(evidence)}`,
      not_seen: "没有发现相反的要求，仍需核实。",
    }[state];
    return `<div class="intent-row"><b>${esc(label)}</b><div>你说：${esc(quote)}<p>${result}</p></div></div>`;
  };
  if (report.blocked)
    return `<section class="discrepancy" role="alert"><h3>先对一下你的原意</h3>${report.issues.map(row).join("")}<small>已暂停，不会按这份方案选器件或绘图。</small></section>`;
  return `<details class="engineering"><summary>对照原话 · ${report.rows.length} 处</summary>${report.rows.map(row).join("")}<small>只核对能识别的部分说法，不代表电路已经验证。</small></details>`;
}

function correctionActions(d) {
  const ask = d.alignment.issues.some((r) => r.state === "unclear");
  return `<p>${ask ? "请直接补充最终数量。" : `我会重新核对「${esc(d.alignment.issues[0].label)}」。输入框里未发送的文字不会带上。`}</p>
    <div class="actions">${ask ? "" : btn("recheck", !selected ? "选择模型再修正" : "按原意重做方案", "primary")}
    ${btn("correct", "自己补充", ask ? "primary" : "outline")}
    ${d.save_key ? btn("saveBrief", "保存本地草案", "link") : ""}</div>
    ${ask || !selected ? "" : `<small>${esc(names[selected])} · 重新请求可能计费，不会自动绘图。</small>`}`;
}

function openGuide() {
  if (!hasGuide(draft) || busy) return;
  const slots = questionSlots(draft);
  const questions = slots.map((i) => draft.architecture.plan.questions[i]);
  const fields = questions
    .map(
      (q, i) => `<fieldset>
    <legend><span>0${i + 1}</span>${esc(q.ask)}</legend>
    <div class="guide-options">${q.options.map((o, n) => `<button type="button" data-pick="${n}" aria-pressed="false"><b>${esc(o.answer)}</b><small>${esc(o.why)}</small></button>`).join("")}</div>
    <div class="guide-other"><input aria-label="${esc(q.topic)}" placeholder="${q.options.length ? "也可以写自己的答案" : "写下你希望的效果"}" maxlength="400" autocomplete="off" value="${esc(draft.unsent?.[i] ?? "")}"><button type="button" data-later>暂不决定</button></div>
    </fieldset>`,
    )
    .join("");
  dialog(
    "逐项回答",
    `<p class="sub">${esc(draft.text.split("；补充：")[0])}</p><p class="sub">下面是建议。可以自己改写，没想好就留空。</p>
    <div id="guideFields">${fields}</div>
    <div class="guide-review"><b>这次补充</b><p id="guideSummary" aria-live="polite"></p>
    ${words.value.trim() ? "<p>对话框里未发出的文字会保留，不会一并发送。</p>" : ""}
    <div class="actions"><small id="guideNote"></small><button type="button" class="primary" id="guideSubmit"></button></div></div>`,
    "guide-dialog",
  );
  const submit = $("#guideSubmit"),
    rows = $all("#guideFields fieldset");
  function update() {
    const facts = [];
    draft.unsent = rows.map((row, i) => {
      const answer = row.querySelector("input").value;
      for (const button of row.querySelectorAll("[data-pick]")) {
        button.setAttribute(
          "aria-pressed",
          questions[i].options[button.dataset.pick].answer === answer,
        );
      }
      if (answer.trim())
        facts.push(`${questions[i].topic.trim()}：${answer.trim()}`);
      return answer;
    });
    const summary = facts.join("；");
    const count = [...(draft.text + "；补充：" + summary)].length;
    $("#guideSummary").textContent =
      summary || "还没选择。留空的项目不会替你决定。";
    submit.textContent = !selected ? "选择模型再继续" : "发送并更新预览";
    const command = draft.unsent.some(isExecution);
    submit.disabled = command || !facts.length || count > 400;
    $("#guideNote").textContent = command
      ? "执行指令请发到对话框，不会记作设计条件。"
      : count > 400
        ? `合计超过 400 字，请精简 ${count - 400} 字。`
        : !selected
          ? "尚未选择模型，已保留答案。"
          : `${names[selected]} · 可能计费，不会绘图。`;
  }
  rows.forEach((row, i) => {
    const input = row.querySelector("input");
    input.oninput = update;
    row.onclick = (event) => {
      const button = event.target.closest("button");
      if (!button) return;
      input.value = button.hasAttribute("data-later")
        ? ""
        : questions[i].options[button.dataset.pick].answer;
      update();
    };
  });
  update();
  submit.onclick = () => {
    if (busy || submit.disabled) return;
    modal.close();
    if (!selected) return settings(true);
    const replies = draft.architecture.plan.questions.map(() => null);
    slots.forEach((slot, i) => { replies[slot] = draft.unsent[i].trim() || null; });
    return preview(null, replies);
  };
}
