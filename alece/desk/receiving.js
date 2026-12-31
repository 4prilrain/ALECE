"use strict";

// File contents travel to the loopback workbench only. The expected hash
// comes from an independent receipt, never from the selected ZIP itself.
function receivePcb() {
  const title = tr("核对收到的 PCB 资料包", "Verify PCB packages");
  const field = (n, label) => `<fieldset id="packageSet${n}" ${n === 2 ? "disabled hidden" : ""}>
    <legend>${label}</legend>
    <label>${tr("选择原始 ZIP", "Original ZIP")}<input id="packageZip${n}" type="file" accept=".zip" required></label>
    <div class="receipt-choice">
      <label>${tr("单独取得的回执（JSON）", "Independent receipt (JSON)")}<input id="packageReceipt${n}" type="file" accept=".json"></label>
      <label>${tr("或粘贴核验码（SHA-256）", "Or paste SHA-256")}<input id="packageHash${n}" type="text" spellcheck="false" autocomplete="off" maxlength="96" placeholder="${tr("64 位十六进制码", "64 hexadecimal digits")}"></label>
    </div>
  </fieldset>`;
  dialog(title, `<p class="sub">${tr("请从原工作台或发送人另行取得核验码或回执。仅凭与 ZIP 一起收到的文件，无法确认来源。", "Get the receipt or hash independently from the sender. A file accompanying the ZIP cannot prove its origin.")}</p>
    <form id="packageForm">
      ${field(1, tr("待核对的工程", "Original package"))}
      <label class="package-option"><input id="comparePackages" type="checkbox">${tr("与另一份资料逐项对照", "Compare with a second package")}</label>
      ${field(2, tr("第二份工程", "Second package"))}
      <small>${tr("每份最多 128 MB。只在本机读取，不解压、不调用模型、不启动 EDA。", "Up to 128 MB each. Local only. No extraction, model calls or EDA sessions.")}</small>
      <button id="verifyPackage" class="primary" type="submit">${tr("核对资料包", "Verify package")}</button>
    </form>
    <section id="packageReport" role="status" aria-live="polite"></section>
    <section id="receiveSession" role="status" aria-live="polite"></section>`, "pcb-review");
  modal.scrollTop = 0;
  const form = $("#packageForm"), report = $("#packageReport"), compare = $("#comparePackages");
  const second = $("#packageSet2"), submit = $("#verifyPackage");
  const session = $("#receiveSession");
  let running = false, watching = 0, ticket = null, closed = false, selectedZip = null;
  function discard(value = ticket) {
    if (value === ticket) ticket = null;
    if (value) call("discard_received_pcb",{ticket:value}).catch(()=>{});
  }
  modal.addEventListener("close", () => {
    closed = true;
    ++watching;
    discard();
    form.reset();
    report.replaceChildren();
  }, {once:true});
  const visible = () => !closed && modal.open && session.isConnected;
  function enableEdit(last) {
    const selected = selectedZip;
    if (!selected || last.sha256 !== selected.sha) return;
    const box = document.createElement("div");
    box.className = "received-copy";
    box.innerHTML = `<button id="copyReceived" class="primary" type="button">${tr("新建编辑副本","Create working copy")}</button><p role="status"></p>`;
    session.querySelector("details").append(box);
    const button = box.querySelector("button");
    button.onclick = async () => {
      if (button.disabled || !visible() || selectedZip !== selected || running) return;
      button.disabled = true;
      box.querySelector("p").textContent = tr("正在复核 ZIP、图纸和重开记录…","Checking the ZIP, drawings and LCEDA record…");
      try {
        const res = await fetch("/api/copy_received_pcb", {
          method:"POST", headers:{"Content-Type":"application/octet-stream","X-ALECE":key,
            "X-ALECE-Confirm":"editable-copy","X-ALECE-Reopen":last.id},body:selected.zip
        });
        const copy = await res.json();
        if (!res.ok || copy.sha256 !== selected.sha)
          throw Error(copy.error || tr("未能核对副本。","Copy check failed."));
        if (box.isConnected && selectedZip === selected) {
          showEditCopy(box,copy);
          box.scrollIntoView({block:"nearest"});
        }
      } catch (error) {
        box.querySelector("p").textContent = error.message;
      }
    };
  }
  async function observeSession(active = false) {
    const id = ++watching;
    try {
      const {last} = await call("received_pcb_status");
      if (id !== watching || !visible() || !last) return;
      running = last.state === "running";
      const stamp = esc(last.sha256.slice(0,12));
      const title = tr("最近一次 LCEDA 独立复验", "Latest independent LCEDA check");
      if (running) {
        session.innerHTML = `<p><b>${title} · ${stamp}</b></p><p>${tr("正在独立目录中用嘉立创 EDA 重开副本，读取图页、网络、铜层和检查结果。关闭对话框后检查会继续。", "Checking pages, nets, copper and design rules in a separate project. The check continues if you close this dialog.")}</p>`;
        setTimeout(()=>{ if (visible() && id === watching) observeSession(true); },2000);
      } else {
        const r = last.report;
        const passed = last.state === "review" && r?.status === "review" && r.sha256 === last.sha256 && r.order_ready === false;
        const saved = last.state === "saved";
        session.innerHTML = `<details ${active || saved || !passed ? "open" : ""}><summary>${title} · ${stamp}</summary>
          <small>SHA-256　${esc(last.sha256)}</small>
          <p>${tr("本机目录","Local folder")}　<code>runs/pcb-reopens/${esc(last.id)}</code></p>
          ${saved ? `<p>${tr("已找到上次的复验目录。请单独选择对应 ZIP 和独立回执，离线复查记录。当前未重新运行 EDA。","A previous check was found. Verify the corresponding ZIP and independent receipt to check the saved record offline. EDA has not been run again.")}</p>` :
          passed ? `<h4>${last.historical ? tr("上次复验记录与原包相符，本次未运行 EDA","Saved record matches this ZIP. EDA was not run again.") : tr("副本重开通过", "Reopened and verified")}</h4>
          <p>${r.pages} ${tr("页原理图","sheets")}　·　${r.parts} ${tr("个器件","parts")}　·　${r.pads} ${tr("个焊盘","pads")}</p>
          <p>DRC ${r.drc}　·　${tr("飞线","Unrouted")} ${r.ratlines}　·　${tr("已核对浮脚","Reviewed open pins")} ${r.erc_floating.length}</p>
          ${r.revised_pins?.length ? `<p>${tr("复验记录与原模型修订一致","Reopened pads match the reviewed changes")}　·　${esc(r.revised_pins.map(row => row.pin).join("、"))}</p>` : ""}
          ${r.reviewed_parts?.length ? `<p>${tr("复验记录与物料修订一致","Reopened parts match the review")}　·　${esc(r.reviewed_parts.map(row => row.ref).join("、"))}</p>` : ""}
          <p>${tr("请保留复验记录，在另一个副本中继续编辑。实物、库存和投产条件仍待核实。","Keep the evidence and edit a separate copy. Hardware, stock and production remain unverified.")}</p>
          <div class="actions"><button id="openReopened" type="button" class="outline">${tr("打开复验目录","Open check folder")}</button>
          <button id="downloadReopen" type="button" class="outline">${tr("保存复验记录","Save verification record")}</button></div>` :
          `<p class="caution">${esc(last.message || tr("未通过复验。","Verification failed."))}</p>`}</details>`;
        if (passed) {
          enableEdit(last);
          save($("#downloadReopen"),"ALECE-reopen-"+stamp+".json",JSON.stringify(r,null,2),"application/json");
          $("#openReopened").onclick = async () => {
            try { await call("received_pcb_status",{folder:last.id}); }
            catch(e) { session.append(document.createTextNode(e.message)); }
          };
        }
        if (active) session.scrollIntoView({block:"nearest"});
      }
      const trust = report.querySelector("#trustPcb");
      if (trust && !trust.disabled) $("#reopenPackage").disabled = running || !trust.checked;
    } catch (e) {
      if (id === watching && visible())
        session.textContent = tr("无法读取最近的重开状态，请先检查复验目录，避免重复操作。","Check the local verification folder before attempting to reopen again.");
    }
  }
  observeSession();
  function offerReopen(file, offer) {
    ticket = offer;
    const control = document.createElement("div");
    control.className = "receive-eda";
    control.innerHTML = `<h4>${tr("用嘉立创 EDA 独立复验","Verify with LCEDA Pro")}</h4>
      <p>${tr("仅对可信工程使用。下一步会将原生文件写入本机新目录，调用专业版 CLI 重开副本，重查 ERC、DRC 和飞线。无需模型。","Trusted projects only. Writes a new local copy and runs LCEDA Pro CLI to check ERC, DRC and unrouted nets. No model needed.")}</p>
      <label class="package-option"><input type="checkbox" id="trustPcb">${tr("我已独立核实来源，信任这份工程","I have independently verified and trust this source")}</label>
      <button id="reopenPackage" type="button" class="primary" disabled>${tr("确认用 EDA 重开副本","Confirm and open a copy in EDA")}</button>
      <p role="status"></p>`;
    report.append(control);
    const trust = control.querySelector("input"), start = control.querySelector("button");
    const feedback = control.querySelector("[role=status]");
    trust.onchange = () => { start.disabled = !trust.checked || running; };
    start.onclick = async () => {
      if (!visible() || ticket !== offer || !trust.checked || running || start.disabled) return;
      start.disabled = trust.disabled = true;
      ticket = null;
      feedback.textContent = tr("正在核对原始 ZIP…","Checking the original ZIP…");
      try {
        const response = await fetch("/api/reopen_received_pcb", {
          method:"POST", headers:{"Content-Type":"application/octet-stream","X-ALECE":key,
            "X-ALECE-Confirm":"trusted-copy","X-ALECE-Ticket":offer},body:file
        });
        const state = await response.json();
        if (!response.ok || state.state !== "running") throw Error(state.error || tr("未能启动复验。","Unable to start the check."));
        running = true;
        control.remove();
        await observeSession(true);
        if (visible()) session.scrollIntoView({block:"nearest"});
      } catch(e) {
        discard(offer);
        feedback.textContent = e instanceof TypeError ?
          tr("复验状态不明。请先检查本机记录，未自动重试。","Check local records. The result is unknown and was not retried.") : e.message;
        if (visible()) await observeSession();
      }
    };
  }
  function clearSelected() {
    selectedZip = null;
    session.querySelector(".received-copy")?.remove();
  }
  const sync = () => {
    clearSelected();
    discard();
    delete report.dataset.state;
    report.replaceChildren();
    second.disabled = second.hidden = !compare.checked;
    submit.textContent = compare.checked ? tr("核对并对照两份资料", "Verify and compare") : tr("核对资料包", "Verify package");
  };
  form.oninput = sync;
  form.onchange = sync;
  async function readChoice(n) {
    const zip = form.querySelector("#packageZip" + n).files[0];
    const receipt = form.querySelector("#packageReceipt" + n).files[0];
    const text = form.querySelector("#packageHash" + n).value.trim().toLowerCase();
    const prefix = compare.checked ? tr(`第 ${n} 份　`, `Package ${n} · `) : "";
    if (!zip?.size || zip.size > 128000000 || !/\.zip$/i.test(zip.name))
      throw Error(prefix + tr("请选择完整的原始 ZIP 文件，最大 128 MB。", "Select the original ZIP, up to 128 MB."));
    let sha = text, encoded;
    if (receipt) {
      try {
        if (!receipt.size || receipt.size > 64000) throw Error();
        const raw = (await receipt.text()).trim();
        sha = JSON.parse(raw).sha256.trim().toLowerCase();
        encoded = encodeURIComponent(raw);
        if (encoded.length > 60000) throw Error();
      } catch {
        throw Error(prefix + tr("未读到有效的原始回执。请选择 receipt.json 或仅粘贴核验码。", "Choose receipt.json or paste the hash instead."));
      }
      if (text && text !== sha)
        throw Error(prefix + tr("粘贴的核验码和回执不一致，请核实来源。", "The pasted hash and receipt disagree. Check their origin."));
    }
    if (!/^[0-9a-f]{64}$/.test(sha))
      throw Error(prefix + tr("需要独立回执或完整的 64 位核验码。", "A separate receipt or a 64-digit hash is required."));
    return {zip, sha, encoded};
  }
  function save(button, name, data, type) {
    button.onclick = () => {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([data], {type}));
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    };
  }
  const stats = (pairs) => `<dl class="package-stats">${pairs.map(([label,value]) =>
    `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>`;
  function card(p, file) {
    const b = p.board, r = p.receipt;
    const summary = [
      [tr("板框与板厚（mm）", "Size / thickness (mm)"), b.board_mm.join(" × ") + " / " + p.nominal_mm],
      [tr("图页 / 器件 / 物料种类", "Pages / parts / BOM items"), [b.pages, b.parts, p.materials].join(" / ")],
      [tr("焊盘 / 走线段 / 过孔", "Pads / tracks / vias"), [b.pads,b.traces,b.vias].join(" / ")],
      [tr("图页错误 / DRC / 飞线", "Page errors / DRC / unrouted"), [b.sheet_errors,b.drc,b.ratlines].join(" / ")],
      [tr("已核对浮脚 / 制造提示", "Reviewed open pins / notices"), [p.erc.floating,p.warnings].join(" / ")],
    ];
    if (p.repairs) summary.push([tr("原模型修订的物理脚", "Pins revised by the model"), p.repairs.length]);
    if (p.silk) {
      const silk = p.silk;
      summary.push([tr("丝印位号 / 维护标记", "Designators / service labels"), [silk.designators,silk.legends].join(" / ")]);
      summary.push([tr("最小字高 / 笔画（mm）", "Minimum height / stroke (mm)"), [silk.min_height_mm,silk.stroke_mm].join(" / ")]);
      summary.push([tr("文字到开窗至少（mm）", "Text to mask opening, at least (mm)"), silk.min_opening_gap_mm]);
    }
    if (p.part_review) summary.push([tr("物料变动记录", "Component changes"), p.part_review.length]);
    if (p.assembly_plan) {
      const plan = p.assembly_plan;
      summary.push([tr("单板用量 / 表贴候选 / 待确认装配", "Per board / surface candidates / confirm assembly"),
        [plan.per_board,plan.surface_candidates,plan.confirm].join(" / ")]);
      const pending = plan.groups.filter(row => row.mode !== "surface");
      if (plan.matching) {
        const match = plan.matching;
        summary.push([tr("表贴候选顶面 / 底面", "Top / bottom candidates"),
          match.side_counts.T+" / "+match.side_counts.B]);
        summary.push([tr("元件中心跨度（mm）","Component centre span (mm)"),match.span_mm.join(" × ")]);
        summary.push([tr("厂方贴装方向确认","Factory orientation approval"),tr("未确认，请核对贴片图","Pending placement drawing review")]);
      }
      if (pending.length) summary.push([tr("需确认焊接方式的位号", "Check soldering method"),
        pending.map(row => row.refs.join(", ") + " · " + row.code).join(" / ")]);
    }
    if (p.face_view) {
      const counts = p.face_view.objects;
      const holes = ["Drill_PTH_Through.DRL","Drill_NPTH_Through.DRL"];
      summary.push([tr("金属化孔 / 非金属化孔", "Plated / non-plated holes"), holes.map(key => counts[key]).join(" / ")]);
      summary.push([tr("其中槽孔", "Slots included"), holes.reduce((n,key) => n + p.face_view.slots[key], 0)]);
    }
    const coverage = Object.entries(p.usb_projection || {});
    if (coverage.length) {
      const covered = coverage.filter(([, m]) => m.full_width_projected === true);
      summary.push([tr("USB 全线宽投影在地铜内", "USB nets over ground at full width"), covered.length + " / " + coverage.length]);
    }
    if (p.artwork) for (const [face,label] of [["T",tr("顶面","Top")],["B",tr("底面","Bottom")]]) {
      const a = p.artwork[face];
      summary.push([label + tr("阻焊 / 锡膏开口"," mask / paste"), a.openings + " / " + (a.paste_flashes + a.paste_regions)]);
    }
    const repairs = p.repairs?.length ? `<details class="pin-repairs"><summary>${tr("查看接线初稿与最终实接","Compare draft and final wiring")}</summary>
      <p>${tr("初稿来自原工程复核记录。实接已与原生图页、PCB 和物料表核对，实物功能仍待验证。","Draft labels come from the original review. Final connections match the native sheets, PCB and BOM. Physical function is untested.")}</p>
      ${stats(p.repairs.map(row => [row.pin + " · " + row.part,
        row.before + " → " + (row.net ?? tr("无外接网络","No external net")) + " · " + row.pads + tr(" 个焊盘"," pad(s)")]))}</details>` : "";
    const types = {
      pull:tr("新增上拉","Added pull-up"), capacitor:tr("新增电容","Added capacitor"),
      selection:tr("换料","Replacement"), material:tr("物料复核","BOM review"),
      supplement:tr("接线时补件","Added during wiring"), removed:tr("撤销位号","Removed reference")
    };
    const materials = p.part_review?.length ? `<details class="reviewed-parts"><summary>${tr("查看原模型复核的物料与实接","Review component changes and final connections")}</summary>
      ${p.part_review.map(row => `<h5>${esc(types[row.kind])} · ${esc(row.ref)}</h5>
        ${row.part ? `<p>${esc(row.previous ? row.previous + " → " : "")}${esc(row.part)}　${esc(row.value || row.model)}</p>
        ${stats(row.terminals.map(e => [e.pin, (e.net ?? tr("无外接网络","No external net")) + " · " + e.pads + tr(" 个焊盘"," pad(s)")]))}` :
        `<p>${tr("已核对原理图、PCB 和物料表，均未再使用此位号。","Absent from the schematic, PCB and BOM.")}</p>`}`).join("")}</details>` : "";
    const projection = coverage.length ? `<details class="usb-projection"><summary>${tr("查看 USB 走线下方的地铜","Inspect ground below USB traces")}</summary>
      <p>${tr("余量按走线边缘量到地铜边界和钻孔。几何覆盖不能证明回流连续或阻抗达标。","Margins run from the trace edge to the ground boundary and drill edges. Geometry does not prove return continuity or impedance.")}</p>
      ${stats(coverage.map(([net,m]) => [net,m.status !== "review" ? tr("无法确认，请逐层复核","Unknown. Check each layer.") :
        (m.full_width_projected ? tr("覆盖全宽","Full width") : tr("覆盖不足","Partial coverage")) +
        (m.boundary_margin_mm == null ? tr(" · 中心线超出 "," · Centreline outside ") + m.outside_mm : tr(" · 地铜余量 "," · Ground margin ") + m.boundary_margin_mm) +
        tr(" mm · 钻孔余量 "," mm · Drill margin ") + m.hole_margin_mm + " mm"]))}</details>` : "";
    return `<article class="verified-package"><h4>${esc(file.name)}</h4>${stats(summary)}${holeReview(p.hole_process)}${smtReview(p.smt_process)}${repairs}${materials}${projection}
      <p>${tr("完整解压后的工程入口", "Project after extraction")}　<code>${esc(p.entry)}</code></p>
      <details><summary>${tr("核验码与工程版本", "Hash and version")}</summary><small>SHA-256　${esc(r.sha256)}<br>${tr("工程版本", "Version")}　${esc(r.version)}</small></details></article>`;
  }
  function differences(d) {
    const s = d.summary;
    const same = v => v ? tr("相同","Same") : tr("有变化","Changed");
    return `<h4>${tr("两版差异", "Comparison")}</h4>` + stats([
      [tr("原理图 / 拼板", "Schematic / panel"), same(s.schematics_identical) + " / " + same(s.panel_identical)],
      [tr("物料与封装 / 摆放变化", "Materials / placement changes"), s.materials + " / " + s.placements],
      [tr("前一份 / 后一份独有的端点组", "Unique groups before / after"), s.connections.before + " / " + s.connections.after],
      [tr("走线或过孔变化的端点组", "Groups with route changes"), s.routing],
      [tr("安装孔变化 / 地铜记录", "Mount changes / ground plane"), s.mounts + " / " + same(s.ground_identical)],
      [tr("顶层文字与笔画变化", "Changed top silkscreen labels"),
        s.lettering == null ? tr("旧版资料不足", "Missing earlier evidence") : s.lettering],
      [tr("自定义锡膏开口变化的位号", "Changed custom paste patterns"), s.stencils],
    ]) + `<div class="actions"><button type="button" id="saveDiff" class="outline">${tr("保存详细对照网页", "Save comparison page")}</button>
      <button type="button" id="saveDiffJSON" class="outline">${tr("保存对照数据", "Save comparison data")}</button></div>`;
  }
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    clearSelected();
    discard();
    const pair = compare.checked;
    delete report.dataset.state;
    for (const el of form.elements) el.disabled = true;
    report.textContent = tr("正在逐项核对工程和制造资料…", "Checking the project and manufacturing files…");
    try {
      const choices = [await readChoice(1)];
      if (pair) choices.push(await readChoice(2));
      if (!visible()) return;
      const headers = {"X-ALECE": key, "Content-Type": "application/octet-stream",
        "X-ALECE-First-Size": String(choices[0].zip.size), "X-ALECE-First-SHA256": choices[0].sha};
      if (pair) headers["X-ALECE-Second-SHA256"] = choices[1].sha;
      if (choices[0].encoded) headers["X-ALECE-First-Receipt"] = choices[0].encoded;
      if (choices[1]?.encoded) headers["X-ALECE-Second-Receipt"] = choices[1].encoded;
      const response = await fetch("/api/inspect_pcb_packages", {
        method:"POST", headers, body:new Blob(choices.map(item => item.zip))
      });
      const data = await response.json();
      if (!visible()) { discard(data.reopen_ticket); return; }
      if (!response.ok || data.error || data.status !== "verified" || data.order_ready !== false ||
          data.packages?.length !== choices.length || !!data.difference !== pair ||
          choices.some(({zip,sha},i) => data.packages[i].receipt?.sha256 !== sha ||
            data.packages[i].receipt?.bytes !== zip.size || data.packages[i].receipt?.order_ready !== false)) {
        discard(data.reopen_ticket);
        throw Error(data.error || tr("未取得完整核对结果。", "The verification result is incomplete."));
      }
      report.innerHTML = `<h3>${tr("资料与原始回执相符", "Files match their receipts")}</h3>
        <p class="caution">${tr("这里显示原工程的检查记录。本次未重新运行 ERC 或 DRC，未验证库存与实物，请勿据此下单或上电。", "Original project records only. No new ERC, DRC, stock or hardware tests. Do not order or power up on this basis.")}</p>
        ${data.difference ? differences(data.difference) : ""}
        ${data.packages.map((p,i)=>card(p,choices[i].zip)).join("")}
        <div class="actions"><button type="button" class="outline" id="saveReceiptCheck">${tr("保存核对摘要", "Save verification summary")}</button>
        ${!pair && data.atlas ? `<button type="button" class="outline" id="saveAtlas">${tr("保存逐脚对照网页", "Save pin explorer")}</button>` : ""}</div>`;
      const ids = choices.map(v => v.sha.slice(0,12)).join("-");
      const summary = {status:data.status,order_ready:false,packages:data.packages,difference:data.difference?.summary};
      save($("#saveReceiptCheck"), "ALECE-check-"+ids+".json", JSON.stringify(summary,null,2), "application/json");
      if (!pair && data.atlas) save($("#saveAtlas"), "ALECE-pins-"+ids+".html", data.atlas, "text/html;charset=utf-8");
      if (pair) {
        save($("#saveDiff"), "ALECE-compare-"+ids+".html", data.difference.html, "text/html;charset=utf-8");
        save($("#saveDiffJSON"), "ALECE-compare-"+ids+".json", JSON.stringify(data.difference.json,null,2), "application/json");
      } else if (data.reopen_ticket) {
        selectedZip = choices[0];
        offerReopen(choices[0].zip, data.reopen_ticket);
        if (data.packages[0].saved_report || data.packages[0].saved_record_invalid)
          await observeSession(true);
      }
    } catch (e) {
      report.dataset.state = "error";
      report.textContent = tr("未能完成核对。", "Not verified. ") + (e instanceof TypeError ? tr("请检查本机工作台连接和文件是否可读。", "Check the local workbench and selected files.") : e.message);
    } finally {
      for (const el of form.elements) el.disabled = false;
      second.disabled = !pair;
      if (visible()) report.scrollIntoView({block:"nearest"});
    }
  };
}
