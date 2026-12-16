"use strict";
// 'proposed' is a recipe against the open board. 'saved' requires TWO audited
// versions. An edited or invalidated proposal must never fall back to a saved diff.
let comparison = null;
let marksVisible = true;
function comparing(mode) {
  comparison = mode;
  marksVisible = true;
  drawChanges();
}
function impactSummary(diff, saved) {
  const { parts, modules, host, wiring, allocated_ma: load, nets } = diff;
  const counts = ([a, b]) => (a === b ? `${a}` : `${a} → ${b}`);
  const chips = (labels, kind) =>
    labels
      .map(
        (name) =>
          `<b class="${kind}">${kind === "added" ? "＋" : "−"} ${esc(name)}</b>`,
      )
      .join("");
  const lines = [];
  if (parts.added.length || parts.removed.length)
    lines.push(
      `<div>${ic("board")}<span>主板串口 ${chips(parts.added, "added")}${chips(parts.removed, "removed")}</span></div>`,
    );
  if (modules.added.length || modules.removed.length)
    lines.push(
      `<div>${ic("sun")}<span>外接光照 ${chips(modules.added, "added")}${chips(modules.removed, "removed")}<small>经主板 ${esc(host)} 接扩展板，不计入主板物料。</small></span></div>`,
    );
  const pins = wiring
    .map(
      (w) =>
        `<li>${esc(w.ref)}.${esc(w.pin)}　${esc(w.before || "未接")} → ${esc(w.after || "未接")}</li>`,
    )
    .join("");
  const verb = saved ? "两版回读 · 与方案一致" : "方案预估";
  return `<section class="impact" data-mode="${saved ? "saved" : "proposed"}">
  <div class="diff-title"><strong>${verb}</strong><button data-act="locateChanges">在板上看 ${ic("jumpmark")}</button></div>
  ${lines.join("")}
  <details><summary>主板 ${counts(parts.count)} 件 · 预留 ${counts(load)} mA</summary>
    <p>${nets.count[0] === nets.count[1] ? "主板网络数量不变" : "主板网络 " + counts(nets.count) + " 个"}。电流是设计预留，未实测。</p>
    ${pins ? `<ul>${pins}</ul>` : "<p>主板器件和引脚连接不变。</p>"}
    <p>${saved ? "已对照主板元件增减、引脚和网络。外接模块和预留电流取自两版方案。" : "标记是预计变动的位置，未执行绘制。"}橙线只标出增减的信号网络，不代表所有布线差异。</p>
  </details>
  ${saved ? btn("origin", ic("branch") + " 打开原版 · " + esc(versionName(viewed.origin.id)), "origin") : ""}
  </section>`;
}
function drawChanges() {
  const slot = $("#map-state");
  if (!slot || tab !== "map") return;
  const saved = comparison === "saved";
  const diff = saved
    ? viewed?.impact
    : comparison === "proposed"
      ? draft?.impact
      : null;
  $("#diff-marks")?.remove();
  const drawing = $("#drawing");
  drawing.classList.toggle("marked", Boolean(diff && marksVisible));
  slot.innerHTML = diff
    ? `<button data-act="marks" aria-pressed="${marksVisible}">${ic("branch")}${saved ? "两版对照" : "改动预览"}<span>${marksVisible ? "隐藏" : "显示"}</span></button>`
    : `${ic("trace")} 当前版本 · 只读`;
  const hint = $(".plot-foot .hint");
  hint.textContent =
    diff && marksVisible
      ? saved
        ? "橙色标记 · 对比原版"
        : "橙色标记 · 尚未写入"
      : "点选元件查看物料";
  if (!diff || !marksVisible) return;
  // Keep a pointer-transparent overlay inside the zoomed SVG. Coordinates here
  // are in millimetres; unlike the SVG, LCEDA measures Y up from the bottom.
  const height = Number(viewed.proposal.board_mm[1]);
  const changes = diff.signals
    .map(
      ([x, y, u, v]) =>
        `M${Number(x)} ${height - y}L${Number(u)} ${height - v}`,
    )
    .join("");
  const boxes = Object.entries(diff.points)
    .map(([ref, [x, y]]) => {
      const added = diff.parts.added.includes(ref),
        removed = diff.parts.removed.includes(ref);
      const host = ref === diff.host;
      const w = host ? 11.7 : added || removed ? 9.2 : 11.6,
        h = host || added || removed ? 4.2 : 11.2;
      const label =
        (added ? "＋ " : removed ? "− " : host ? "↗ " : "") + esc(ref);
      const ghost = (added && !saved) || (removed && saved);
      return `<g class="${ghost ? "ghost" : "real"}" transform="translate(${Number(x)} ${height - y})" data-mark="${esc(ref)}">
     <rect class="region" x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx=".65"/>
     ${ghost ? `<path d="M-2.54 0h.02 M0 0h.02 M2.54 0h.02" stroke="#ffbb6f" stroke-width="1.22" stroke-linecap="round"/>` : ""}
     <g transform="translate(${host ? 0 : added || removed ? -2.1 : 4.35} ${host || added || removed ? h / 2 + 0.96 : -h / 2})"><rect x="-2.25" y="-1" width="4.5" height="2" rx=".35" fill="#ffad64"/><text text-anchor="middle" y=".41">${label}</text></g>
   </g>`;
    })
    .join("");
  drawing.insertAdjacentHTML(
    "beforeend",
    `<g id="diff-marks" aria-hidden="true" transform="scale(${1 / 0.0254})">${changes ? `<path class="new-signals" d="${changes}"/>` : ""}${boxes}</g>`,
  );
}
