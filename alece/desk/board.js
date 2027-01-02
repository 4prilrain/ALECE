"use strict";
// Schematic package symbols, not mask geometry. Positions, terminals and copper
// come from the independent EDA readback in mil, with Y increasing upwards.
function boardMap({ board, proposal, materials }) {
  const [w, h] = proposal.board_mm.map((mm) => Number(mm) / 0.0254);
  const rect = (x, y, width, height, fill, rx = 4) =>
    `<rect x="${x - width / 2}" y="${y - height / 2}" width="${width}" height="${height}" fill="${fill}" rx="${rx}"/>`;
  const circle = (x, y, r, fill) =>
    `<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}"/>`;
  const line = ([layer, x, y, u, v, width]) =>
    `<path d="M${x} ${y}L${u} ${v}" stroke="${layer === 1 ? "#70e2c1" : "#60b5f2"}" stroke-width="${width}"/>`;
  const via = ([x, y, d, hole]) =>
    circle(x, y, d / 2, "#e7b66e") + circle(x, y, hole / 2, "#132e34");
  const hole = ([x, y, d]) =>
    circle(x, y, d / 2 + 9, "#479988") +
    circle(x, y, d / 2 + 2, "#0c3035") +
    circle(x, y, d / 2, "#0e292e");
  const gold = "url(#metal)",
    black = "url(#package)",
    steel = "url(#steel)",
    ink = "#0b2228";
  function component(part) {
    const { ref } = part,
      [x, y] = part.at.map(Number),
      [tx, ty] = part.label.map(Number);
    const pins = part.pins.map((p) => [p[0] - x, p[1] - y]);
    const item = materials.find((m) => m.refs.includes(ref));
    let body = "",
      term = "",
      legend = "";
    if (item.footprint === "SOT-23-6" && pins.length === 6) {
      for (const [a, b] of pins) term += rect(a, b, 21, 40, gold, 3);
      body = rect(0, 0, 116, 65, black, 6) + circle(-38, -16, 6, "#cbd8d4");
    } else if (ref === "U1") {
      for (const [a, b] of pins) {
        const side = Math.abs(a) > Math.abs(b);
        term += rect(a, b, side ? 56 : 12, side ? 12 : 56, gold, 2);
      }
      body =
        rect(0, 0, 282, 282, ink, 10) +
        rect(0, 0, 268, 268, black, 7) +
        circle(-106, -106, 12, "#0b1c21") +
        circle(-106, -106, 8, "#9dadac");
      // Fit the full part number inside the 268 mil package face.
      const width = Math.min(268 - 2 * 12, Array.from(item.model).length * 39 * 0.6);
      legend = `<text text-anchor="middle" class="silk" x="0" y="9" textLength="${width}" lengthAdjust="spacingAndGlyphs">${esc(item.model)}</text>`;
    } else if (ref === "J1" && !proposal.title) {
      for (const [a, b] of pins)
        term += rect(
          a,
          b,
          Math.abs(a) > 150 ? 38 : 12,
          Math.abs(a) > 150 ? 65 : 48,
          gold,
        );
      body =
        rect(0, -35, 320, 230, steel, 10) +
        rect(0, -148, 349, 30, "#d1dcd8") +
        rect(0, -144, 335, 7, "#6b8286") +
        rect(-92, 21, 42, 50, "#5a6b70") +
        rect(92, 21, 42, 50, "#5a6b70") +
        rect(0, 59, 200, 8, "#d2d7d1");
    } else if (ref.startsWith("J")) {
      body =
        rect(0, 0, pins.length * 100 + 7, 105, "#e0ecce") +
        rect(0, 0, pins.length * 100, 98, ink);
      for (const [a, b] of pins)
        body +=
          rect(a, b, 92, 92, black, 14) +
          rect(a, b, 44, 44, "#0a2226") +
          rect(a, b, 32, 32, gold) +
          rect(a + 3, b + 3, 18, 18, "#ffe4a2", 1);
    } else if (ref === "K1" || ref.startsWith("SW")) {
      for (const [a, b] of pins) term += circle(a, b, 35, gold);
      body =
        rect(0, 0, 218, 134, ink, 8) +
        rect(0, 0, 202, 116, steel) +
        rect(0, 0, 112, 76, "#444f51", 16) +
        rect(0, 0, 91, 60, "#ff9743", 14);
    } else if (ref === "U2") {
      for (const [a, b] of pins) term += rect(a, b, 20, 50, gold);
      body = rect(0, 0, 120, 72, black) + circle(-42, -18, 7, "#cbd8d4");
    } else {
      const small = item.footprint.includes("0402"),
        d = small ? 24 : 36;
      for (const [a, b] of pins) term += rect(a, b, d * 0.83, d + 4, gold);
      body =
        rect(0, 0, d * 1.78, d, steel) +
        rect(0, 0, d * 1.12, d, ref[0] === "C" ? "#cf9a5c" : black, 2);
      if (
        pins.length === 2 &&
        Math.abs(pins[0][1] - pins[1][1]) > Math.abs(pins[0][0] - pins[1][0])
      )
        body = `<g transform="rotate(90)">${body}</g>`;
    }
    const label = esc(ref),
      title = esc(item.model && item.value !== item.model ? `${item.model} · ${item.value}` : item.value);
    return `<g class="part" data-ref="${label}" tabindex="0" role="button" aria-label="${label} · ${title}"><title>${label} · ${title}</title>
      <g transform="translate(${x} ${h - y})"><g transform="scale(1 -1)">${term}<g class="package">${body}</g></g>${legend}</g>
      <text class="ref" x="${tx}" y="${h - ty}">${label}</text></g>`;
  }
  const scale = ([
    width,
    height,
  ]) => `<g class="scale" fill="none"><path d="M0 -54V-122M${w} -54V-122M0 -88H${w / 2 - 114} M${w / 2 + 114} -88H${w} M-48 0H-116M-48 ${h}H-116 M-85 0V${h / 2 - 114}M-85 ${h / 2 + 114}V${h}"/>
    <path d="M-12 -100l24 24M${w - 12} -100l24 24M-97 -12l24 24M-97 ${h - 12}l24 24"/>
    <text x="${w / 2}" y="-74">${Number(width)} mm</text><text transform="translate(-71 ${h / 2}) rotate(-90)">${Number(height)} mm</text></g>`;
  const tracks = board.lines
    .map((l) => l.map(Number))
    .sort(([a], [b]) => b - a)
    .map(line)
    .join("");
  return `<svg id="drawing" viewBox="-155 -165 ${w + 226} ${h + 244}" aria-label="元件定位示意图，点选元件可查看物料" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="mask" x2="1" y2="1"><stop stop-color="#237e70"/><stop offset="1" stop-color="#105349"/></linearGradient>
      <linearGradient id="metal" x2=".2" y2="1"><stop stop-color="#ffe39a"/><stop offset="1" stop-color="#e59b4e"/></linearGradient>
      <linearGradient id="package" x2=".4" y2="1"><stop stop-color="#394446"/><stop offset="1" stop-color="#142328"/></linearGradient>
      <linearGradient id="steel"><stop stop-color="#839a9d"/><stop offset=".25" stop-color="#e1e6df"/><stop offset=".75" stop-color="#a8bab5"/><stop offset="1" stop-color="#718286"/></linearGradient>
    </defs>${scale(proposal.board_mm)}
    <g transform="translate(0 ${h}) scale(1 -1)">
      <rect width="${w}" height="${h}" fill="url(#mask)" stroke="#7ab5a2" stroke-width="5"/>
      <g stroke-linecap="round">${tracks}</g>
      ${board.holes.map((m) => hole(m.map(Number))).join("")}${board.vias.map((v) => via(v.map(Number))).join("")}
    </g>${board.parts.map(component).join("")}</svg>`;
}

// One transform for both the original exports and the vector placement view.
// Base size is object-fit:contain; pointer coordinates are relative to its centre.
function nativePreview(picture) {
  const port = picture.parentNode;
  picture.draggable = false;
  port.tabIndex = 0;
  port.setAttribute("aria-label",tr("嘉立创原图。点击放大，拖动平移。键盘可用加减号、方向键和数字 0。","LCEDA drawing. Click to enlarge, drag to pan, or use +, -, arrows and 0."));
  const tools = document.createElement("div");
  tools.className = "native-tools";
  tools.innerHTML = `<span class="preview-name"></span><span class="spacer"></span>
    <span class="native-hint">${tr("点图放大，拖动查看","Click to zoom, drag to pan")}</span>
    ${iconBtn("zoom",tr("缩小","Zoom out"),"minus",.8)}
    <output></output>${iconBtn("zoom",tr("放大","Zoom in"),"plus",1.25)}
    ${iconBtn("zoom",tr("显示完整图纸","Fit drawing"),"fit",0)}`;
  port.before(tools);
  const change = viewport(port, null, picture, tools.querySelector("output"));
  change.reset = () => {
    tools.querySelector(".preview-name").textContent = picture.alt;
    change(0);
  };
  change.reset();
  return change;
}

function viewport(port, onPick, picture = port.querySelector("#drawing"), label = $("#zoom-label")) {
  const native = !onPick;
  let z = 1,
    x = 0,
    y = 0,
    drag;
  function draw() {
    const limitX = Math.max(0, (z * picture.clientWidth - port.clientWidth) / 2),
      limitY = Math.max(0, (z * picture.clientHeight - port.clientHeight) / 2);
    x = Math.min(limitX, Math.max(-limitX, x));
    y = Math.min(limitY, Math.max(-limitY, y));
    picture.style.transform = `translate(${x}px,${y}px) scale(${z})`;
    label.textContent = Math.round(z * 100) + "%";
    port.classList.toggle("pannable", z > 1);
  }
  function zoom(factor, u = 0, v = 0) {
    const next = Math.min(10, Math.max(1, z * factor));
    x = u + ((x - u) * next) / z;
    y = v + ((y - v) * next) / z;
    z = next;
    draw();
  }
  port.onwheel = (e) => {
    if (e.ctrlKey || e.metaKey || (native && z===1 && !e.shiftKey)) return;
    e.preventDefault();
    const b = port.getBoundingClientRect();
    zoom(
      e.deltaY < 0 ? 1.16 : 1 / 1.16,
      e.clientX - b.left - b.width / 2,
      e.clientY - b.top - b.height / 2,
    );
  };
  port.onpointerdown = (e) => {
    if (e.button !== 0 || !e.isPrimary) return;
    drag = {
      x,
      y,
      u: e.clientX,
      v: e.clientY,
      ref: e.target.closest("[data-ref]")?.dataset.ref,
    };
    port.setPointerCapture(e.pointerId);
  };
  port.onpointermove = (e) => {
    if (!drag || !e.isPrimary) return;
    const dx = e.clientX - drag.u,
      dy = e.clientY - drag.v;
    if (Math.abs(dx) + Math.abs(dy) > 5) drag.moved = true;
    if (drag.moved) {
      x = drag.x + dx;
      y = drag.y + dy;
      draw();
    }
  };
  port.onpointerup = (e) => {
    if (!e.isPrimary || !drag) return;
    if (!drag.moved && native) {
      const b = port.getBoundingClientRect();
      zoom(z>1 ? 0 : 2, e.clientX-b.left-b.width/2, e.clientY-b.top-b.height/2);
    } else if (!drag.moved) onPick(drag.ref);
    drag = null;
  };
  port.onlostpointercapture = () => (drag = null);
  port.onkeydown = (e) => {
    const ref = e.target.closest("[data-ref]")?.dataset.ref;
    if (native && ["Enter", " "].includes(e.key)) zoom(z>1 ? 0 : 2);
    else if (ref && ["Enter", " "].includes(e.key)) onPick(ref);
    else if (e.key === "+" || e.key === "=") zoom(1.25);
    else if (e.key === "-") zoom(0.8);
    else if (e.key === "0") zoom(0);
    else if (e.key.startsWith("Arrow")) {
      x += { ArrowLeft: 42, ArrowRight: -42 }[e.key] || 0;
      y += { ArrowUp: 42, ArrowDown: -42 }[e.key] || 0;
      draw();
    } else return;
    e.preventDefault();
  };
  draw();
  return zoom;
}
