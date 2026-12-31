"use strict";

// This view is only for an already checked local project. Uploaded ZIPs stay
// in the separate receiving flow and are never mounted as workbench markup.
function packageEdition(pack) {
  if (pack?.status !== "verified") return 0;
  const match = /^alece\.pcb-review\/([1-9]\d*)$/.exec(pack.format);
  return match ? Number(match[1]) : 0;
}

function showLocalChecks(box, checks) {
  if (!checks) return;
  const pane = box.querySelector("#checks"), headings = [...pane.querySelectorAll("h3.details")];
  if (headings.length !== checks.items.length) throw Error("验收项与本地图纸数量不一致。");
  function line(parent, tag, css, text) {
    const node = document.createElement(tag);
    node.className = css;
    node.textContent = text;
    parent.append(node);
    return node;
  }
  const introduction = pane.querySelector("p");
  introduction.textContent = "本版电路板 "+checks.board_mm.join(" × ")+" mm，板厚 "+checks.thickness_mm+
    " mm。下方引脚和网络来自嘉立创 EDA 重开结果。功能和使用效果仍需实物验证。";
  if (checks.revisions.length) {
    const history = document.createElement("div");
    history.className = "board-history";
    line(history,"strong","","已按后续要求改板，原方案中的尺寸仅供追溯。");
    for (const text of checks.revisions) line(history,"p","revision-text",text);
    introduction.after(history);
  }
  const related = new Map();
  for (const [i,item] of checks.items.entries()) {
    const heading = headings[i], links = heading.nextElementSibling;
    const label = "第 "+item.check+" 项";
    if (!heading.textContent.startsWith(label) || !links?.matches(".links") || !links.querySelector("a"))
      throw Error("验收项与引脚索引不一致。");
    const card = document.createElement("div");
    card.id = "check-"+item.check;
    card.className = "check-card";
    heading.before(card);
    card.append(heading);
    heading.textContent = label+" · "+item.source;
    if (item.quote) line(heading,"span","source-quote","“"+item.quote+"”");
    line(card,"p","check-goal",(checks.revisions.length ? "原方案验收方法　" : "验收方法　")+item.goal);
    if (item.extra) line(card,"strong","extra","未实现的附加设想　"+item.extra);
    const info = document.createElement("details");
    line(info,"summary","","查看原模型当时的判断");
    line(info,"small","","这段记录可能提到已修正的问题或先前的尺寸。请按本版接线和修订记录核对。");
    line(info,"p","assessment",item.assessment);
    if (box.querySelector("#repairs")) line(info,"a","","查看接线和器件修订").href = "#repairs";
    card.append(info);
    line(card,"small","check-result","本版实接引脚和网络");
    card.append(links);
    // Use the regenerated anchors, never parse part numbers from model prose.
    for (const id of new Set([...links.querySelectorAll("a")].map(a=>a.getAttribute("href").slice(1)))) {
      if (!related.has(id)) related.set(id,[]);
      related.get(id).push({label,card,text:item.quote || item.source});
    }
  }
  for (const [id,rows] of related) {
    const detail = box.querySelector("article#"+CSS.escape(id)+" .lead");
    if (!detail) throw Error("未找到验收项关联的器件或网络。");
    line(detail,"h2","","关联的验收项");
    const list = line(detail,"div","related-checks","");
    for (const row of rows) line(list,"a","",row.label+" · "+row.text).href = "#"+row.card.id;
  }
}

// Walk the approved table one stable input change at a time. Only the
// electrical trace is available on boards without a checked action table.
function inspectActions(box, actions, parts, group, height, shape) {
  if (!actions) return;
  const {inputs, outputs={}, states, mode}=actions;
  const refs=Object.keys(inputs), combined=mode==="combined";
  const nets=new Map([...box.querySelectorAll("#nets .tags a")].map(a=>
    [a.textContent,a.getAttribute("href")]));
  function add(parent,tag,cls,text) {
    const el=document.createElement(tag);
    el.className=cls;
    el.textContent=text;
    if (tag==="button") el.type="button";
    parent.append(el);
    return el;
  }
  const sheet=document.createElement("details");
  sheet.className="action-sheet";
  const lead=box.querySelector("#whole .lead");
  lead.querySelector("h2").before(sheet);
  add(sheet,"summary","",states ? "逐步核对按键与灯" : "查看按键的实接路径");
  add(sheet,"p","action-help",states
    ? "每步代表一次稳定操作。亮圈只标出预计点亮的位置，未运行固件或上电实测。"
    : "从操作键追到实接引脚。只显示接线，未验证按键效果。");
  const keys=add(sheet,"div","action-keys","");
  const tools=add(sheet,"div","action-tools","");
  const status=add(sheet,"div","action-status","");
  status.setAttribute("role","status");
  const traces=add(sheet,"div","action-traces","");
  const buttons=new Map(), markers=new Map();
  for (const [ref,output] of Object.entries(outputs)) {
    const [x,y]=output.centre_mm;
    const ring=shape(group,"circle",{cx:x,cy:height-y,r:2.6,class:"action-lamp","data-lamp":ref});
    markers.set(ref,ring);
  }
  const operators=new Map([...group.querySelectorAll(".operator")].map(a=>[a.dataset.control,a]));
  let current=0, held=new Set(), selected=refs[0];
  function showPath(ref,row,kind) {
    const line=add(traces,"div","action-path","");
    add(line,"small","",kind+" · "+(row.active_high?"高":"低")+"电平"+(row.pads?"有效":"点亮"));
    function link(map,key,label=key) {
      const href=map.get(key);
      if (!href) throw Error("操作路径与本版器件或网络不一致。");
      add(line,"a","",label).setAttribute("href",href);
    }
    link(parts,ref,row.pads ? ref+"."+row.pads.join("/") : ref);
    if (row.contact && row.contact!==row.net) link(nets,row.contact);
    if (row.series) link(parts,row.series);
    link(nets,row.net);
    link(parts,row.pin.split(".")[0],row.pin);
  }
  function update(note="") {
    const state=states?.[current];
    for (const [ref,button] of buttons) {
      const on=states ? held.has(ref) : selected===ref;
      button.textContent=(states ? (on?"松开 ":"按下 ") : "")+ref;
      button.setAttribute("aria-pressed",String(on));
      operators.get(ref).classList.toggle("selected-key",on);
    }
    if (combined) {
      press.disabled=held.size===refs.length;
      release.disabled=!held.size;
    }
    if (states) {
      next.hidden=!state.after_ms;
      if (state.after_ms) {
        const ms=state.after_ms;
        const wait=ms%60000===0 ? ms/60000+" 分钟" : ms/1000+" 秒";
        next.textContent="跳到 "+wait+" 后";
      }
      for (const [ref,ring] of markers) ring.classList.toggle("lit",state.lit.includes(ref));
      status.textContent=(note||"初始状态")+" · "+(state.lit.length ? "预计点亮 "+state.lit.join("、") : "预计全部熄灭");
    } else status.textContent=selected+" · 输入接线";
    traces.replaceChildren();
    showPath(selected,inputs[selected],"输入");
    for (const [ref,output] of Object.entries(outputs)) showPath(ref,output,"灯控");
  }
  function change(list,down) {
    const edge=down?"press":"release", changed=[];
    for (const ref of list) {
      if (down===held.has(ref)) continue;
      selected=ref;
      changed.push(ref);
      if (down) held.add(ref); else held.delete(ref);
      const event=states[current].events.find(e=>e.key===ref && e.edge===edge);
      if (event) current=event.target;
    }
    update((down?"按下 ":"松开 ")+changed.join("、"));
  }
  for (const ref of refs) {
    const button=add(keys,"button","",ref);
    button.dataset.key=ref;
    buttons.set(ref,button);
    button.onclick=()=>{
      if (states) change([ref],!held.has(ref));
      else { selected=ref; update(); }
    };
  }
  let press,release,next;
  if (combined) {
    press=add(tools,"button","hold-all","全部按下");
    release=add(tools,"button","release-all","全部松开");
    press.onclick=()=>change(refs,true);
    release.onclick=()=>change(refs,false);
  }
  if (states) {
    next=add(tools,"button","advance","");
    next.onclick=()=>{
      if (!states[current].after_ms) return;
      current=states[current].target;
      update("定时到期");
    };
    add(tools,"button","reset-actions","回到初始状态").onclick=()=>{
      current=0;
      selected=refs[0];
      held.clear();
      update();
    };
  }
  sheet.ontoggle=()=>group.classList.toggle("checking-actions",sheet.open);
  update();
}

function controlOverlay(box, {panel,ports,size,actions}) {
  // All locations come from the checked board. Never infer a port's facing
  // edge, an operator key or a lamp pairing from the designator text.
  if (!panel && !Object.keys(ports).length) return;
  const whole = box.querySelector("#whole"), svg = whole.querySelector("svg.map");
  const parts = new Map([...box.querySelectorAll("defs #board a")].map(a=>
    [a.getAttribute("aria-label"),a.getAttribute("href")]));
  function shape(parent,kind,attributes={},body="") {
    const node = document.createElementNS("http://www.w3.org/2000/svg",kind);
    for (const [name,value] of Object.entries(attributes)) node.setAttribute(name,String(value));
    node.textContent=body;
    parent.append(node);
    return node;
  }
  const group=shape(svg.querySelector('use[href="#board"]').parentNode,"g",{class:"controls-map"});
  function target(ref,kind,hint) {
    const href=parts.get(ref);
    if (!href) throw Error("操作位置与本版位号不一致。");
    const a=shape(group,"a",{href,class:kind,"aria-label":hint,"data-control":ref});
    shape(a,"title",{},hint);
    return a;
  }
  const [width,height]=size;
  const purposes={reset:"复位",download:"下载",download_aux:"启动选择"};
  for (const [ref,point] of Object.entries(panel?.centres_mm || {})) {
    const [x,y]=[point[0],height-point[1]], key=panel.reserved[ref];
    const [w,h]=key.size_mm, round=key.shape==="round";
    const type=key.service ? purposes[key.service] : "操作键";
    const hint=ref+" · "+type+" · 预留"+(round ? "直径 "+w : " "+w+" × "+h)+" mm";
    const a=target(ref,key.service ? "maintenance" : "operator",hint);
    shape(a,"rect",{x:x-w/2,y:y-h/2,width:w,height:h,rx:round?w/2:0});
    if (!key.service) {
      shape(a,"text",{x,y,"font-size":Math.min(3.3,w/(.9*ref.length),h/2)},ref);
    }
    const lamp=panel.lamp_pairs?.[ref];
    if (lamp) {
      const b=target(lamp.lamp,"indicator",lamp.lamp+" · 对应 "+ref+" 的指示灯中心");
      shape(b,"circle",{cx:lamp.centre_mm[0],cy:height-lamp.centre_mm[1],r:1.4});
    }
  }
  const directions={left:[1,0,"左"],right:[-1,0,"右"],top:[0,1,"上"],bottom:[0,-1,"下"]};
  for (const [ref,port] of Object.entries(ports)) {
    const [dx,dy,edge]=directions[port.edge], [u,v]=port.origin_mm;
    const x=dx===0 ? u : dx>0 ? 0 : width;
    const y=dy===0 ? height-v : dy>0 ? 0 : height;
    const a=target(ref,"plug",ref+" · 顶视图从"+edge+"侧插入 · "+port.mpn);
    const distance=port.inset_mm;
    shape(a,"path",{d:"M -1.4 0 H "+distance+" m -1.6 -1.4 1.6 1.4 -1.6 1.4",
      transform:"translate("+x+" "+y+") rotate("+(Math.atan2(dy,dx)*180/Math.PI)+")"});
  }
  const toggle=document.createElement("input"), label=document.createElement("label");
  toggle.type="checkbox";
  toggle.id="showControls";
  toggle.className="switch show-controls";
  toggle.checked=true;
  label.htmlFor=toggle.id;
  label.textContent=tr("操作位置","Controls");
  svg.before(toggle,label);
  const help=document.createElement("div");
  help.className="controls-note";
  const notes=[];
  if (panel?.controls) notes.push("绿色轮廓为按键预留");
  if (panel?.recessed) notes.push("橙圈为维护键");
  if (Object.keys(panel?.lamp_pairs || {}).length) notes.push("红点为配对灯中心");
  if (Object.keys(ports).length) notes.push("蓝箭头为插入方向");
  help.textContent=notes.join("，")+"。标记仅供定位，未验证实物配合。";
  whole.querySelector("aside").append(help);
  inspectActions(box,actions,parts,group,height,shape);
}

function projectExplorer(target, data, host) {
  const shadow = host.attachShadow({mode:"open"});
  shadow.append($("#pinStyle").content.cloneNode(true));
  const box = document.createElement("div");
  box.className = "atlas";
  const fragment = document.createElement("template");
  fragment.innerHTML = data.page;
  const tree = fragment.content;
  const links = tree.querySelectorAll("a");
  if (tree.querySelector("script,style,link,iframe,form,base,object,embed,img,[style]") ||
      !tree.querySelector("article#whole") || !links.length)
    throw Error("逐脚对照的页面结构不完整。");
  for (const el of tree.querySelectorAll("[data-zoom],[data-flip]")) {
    for (const k of ["zoom","flip"]) {
      if (!el.dataset[k]) continue;
      const matrix = el.dataset[k];
      if (!/^matrix\(-?[\d.]+(?:,-?[\d.]+){5}\)$/.test(matrix))
        throw Error("逐脚对照的视图变换无效。");
      el.style.setProperty("--"+k, matrix);
    }
  }
  box.append(tree);
  const nav = box.querySelector("nav");
  nav.querySelector('a[href="../先读我.html"]')?.remove();
  const back = document.createElement("button");
  back.type = "button";
  back.textContent = tr("上一步", "Back");
  back.disabled = true;
  nav.prepend(back);
  const photo = document.createElement("div");
  photo.hidden = true;
  photo.innerHTML = '<div class="photo-heading"><h2></h2><button type="button">放大图纸</button></div><div class="picture"><img alt=""></div>';
  nav.after(photo);
  const image = photo.querySelector("img"), resize = photo.querySelector("button");
  function zoomPhoto(large) {
    image.classList.toggle("large",large);
    resize.textContent = large ? tr("适应窗口","Fit") : tr("放大图纸","Enlarge");
    if (!large) image.parentNode.scrollTo(0,0);
  }
  image.onclick = resize.onclick = () => zoomPhoto(!image.classList.contains("large"));
  for (const [id,hint] of [["library","输入位号或立创料号"],["nets","输入网络名"]]) {
    const section = box.querySelector("#"+id);
    const search = document.createElement("div");
    search.className = "finder";
    search.innerHTML = '<input type="search"><small role="status"></small>';
    const input = search.firstChild, count = search.lastChild;
    input.placeholder = hint;
    input.setAttribute("aria-label", hint);
    const tags = section.querySelector(".tags");
    tags.before(search);
    const candidates = [...tags.querySelectorAll("a")];
    input.oninput = () => {
      const query = input.value.trim().toUpperCase();
      let shown = 0;
      for (const a of candidates) {
        a.hidden = !a.textContent.toUpperCase().includes(query);
        if (!a.hidden) ++shown;
      }
      count.textContent = shown+" / "+candidates.length;
    };
    input.onkeydown = e => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        const matches = candidates.filter(a=>!a.hidden);
        const exact = matches.find(a=>a.textContent.split(" · ")[0].toUpperCase()===input.value.trim().toUpperCase());
        if (exact || matches.length === 1) (exact || matches[0]).click();
      }
    };
    input.oninput();
  }
  if (data.silk) {
    const ink = data.silk;
    const stats = document.createElement("p");
    stats.textContent = "顶层丝印已核对 "+ink.designators+" 个位号和 "+ink.legends+
      " 个维护键标记。最小字高 "+ink.min_height_mm+" mm，笔画 "+ink.stroke_mm+
      " mm，文字到阻焊开窗至少 "+ink.min_opening_gap_mm+" mm。";
    box.querySelector("#whole .lead").append(stats);
  }
  const assembly = box.querySelector("#assembly");
  if (assembly) {
    const quantity = document.createElement("div");
    quantity.className = "quantity";
    quantity.innerHTML = '<label>计划板数　<input type="number" min="1" max="999999" step="1" required value="1"></label><span role="status"></span>';
    assembly.querySelector("h3").before(quantity);
    const input = quantity.querySelector("input");
    const rows = [...assembly.querySelectorAll(".material")].map(row => {
      const total = document.createElement("div");
      total.className = "batch";
      row.querySelector(".units").append(total);
      return {total, count:Number(row.dataset.count), surface:row.dataset.mode==="surface"};
    });
    input.oninput = () => {
      const n = input.valueAsNumber;
      const valid = input.validity.valid && Number.isSafeInteger(n);
      let all = 0, surface = 0;
      for (const row of rows) {
        all += row.count;
        if (row.surface) surface += row.count;
        row.total.textContent = valid && n > 1 ? "合计 "+n*row.count+" 件" : "";
      }
      quantity.querySelector("[role=status]").textContent = valid
        ? "共 "+n*all+" 件，表贴候选 "+n*surface+" 件，另有 "+n*(all-surface)+" 件待确认装配"
        : "请填 1 至 999999 的整数。";
    };
    input.oninput();
  }
  showLocalChecks(box,data.checks);
  controlOverlay(box,data);
  for (const input of box.querySelectorAll('figure > input[type="checkbox"]')) {
    const label = input.nextElementSibling;
    if (!label || label.htmlFor !== input.id) throw Error("板图开关与图层说明不匹配。");
    const pair = document.createElement("span");
    pair.className = "layer-option";
    input.before(pair);
    pair.append(input,label);
  }
  // A click inside the shared SVG <use href="#board"> is retargeted
  // to that instance. Keep one real link layer in the active view so
  // Shadow DOM navigation never changes the workbench URL.
  const targets = document.createElementNS("http://www.w3.org/2000/svg","g");
  targets.setAttribute("class","pad-targets");
  for (const link of box.querySelectorAll("defs #board a")) targets.append(link.cloneNode(true));
  shadow.append(box);
  const stack = [];
  let current = "#whole";
  function go(href, remember=true) {
    const match = /^P([1-9]\d?)\.png$/.exec(href);
    const drawing = href === "layout.png" ? target.layout : match ? target.pages[Number(match[1])-1] : null;
    const item = href.startsWith("#") ? shadow.getElementById(href.slice(1)) : null;
    if (!drawing && !item) return;
    if (remember && href !== current) {
      stack.push({href:current, y:host.scrollTop});
      if (stack.length > 100) stack.shift();
    }
    current = href;
    back.disabled = !stack.length;
    for (const link of nav.querySelectorAll("a")) {
      if (link.getAttribute("href") === (href.startsWith("#check-") ? "#checks" : href)) link.setAttribute("aria-current","location");
      else link.removeAttribute("aria-current");
    }
    photo.hidden = !drawing;
    for (const pane of box.querySelectorAll("main,section,footer")) pane.hidden = !!drawing;
    if (drawing) {
      image.alt = photo.querySelector("h2").textContent = match ? "原理图 · 第 "+match[1]+" 页" : "嘉立创 EDA 重开后的 PCB";
      image.src = drawing;
      zoomPhoto(false);
      host.scrollTop=0;
      return;
    }
    if (item.matches("article")) {
      box.querySelector("article.active")?.classList.remove("active");
      item.classList.add("active");
      item.querySelector('use[href="#board"]').parentNode.append(targets);
      host.scrollTop=0;
    } else {
      const offset = item.getBoundingClientRect().top-host.getBoundingClientRect().top;
      host.scrollTop += offset - (getComputedStyle(nav).position==="sticky" ? nav.offsetHeight : 0)
        - (item.matches("section") ? 0 : 6);
    }
    item.tabIndex = -1;
    item.focus({preventScroll:true});
  }
  function previous() {
    const old = stack.pop();
    if (old) {
      go(old.href,false);
      host.scrollTop=old.y;
    }
  }
  back.onclick=previous;
  box.addEventListener("click", e=>{
    const link = e.target.closest("a");
    if (!link) return;
    e.preventDefault();
    go(link.getAttribute("href"));
  });
  box.addEventListener("auxclick",e=>e.preventDefault());
  box.addEventListener("keydown",e=>{
    if (e.altKey && e.key==="ArrowLeft") {
      e.preventDefault();
      previous();
    }
  });
  go("#whole");
}

async function openPinExplorer() {
  const target = draft, pack = target?.preflight?.package;
  if (busy || packageEdition(pack) < 6 || modal.open) return;
  dialog(tr("从电路板查到原理图","Explore PCB connections"),
    '<div id="pinViewer" aria-busy="true"><p role="status">正在核对本地工程、资料包和图纸版本…</p></div>',"pin-dialog");
  const host = $("#pinViewer");
  modal.addEventListener("close",()=>host.remove(),{once:true});
  try {
    const data = await call("pcb_explorer",{name:target.id,expected_version:target.version,sha256:pack.sha256});
    if (!host.isConnected || !modal.open || target !== draft) return;
    if (data.sha256 !== pack.sha256 || data.version !== target.version)
      throw Error("逐脚对照与当前版本不一致。");
    host.replaceChildren();
    projectExplorer(target,data,host);
  } catch (err) {
    if (!host.isConnected) return;
    const warning = document.createElement("p");
    warning.setAttribute("role","alert");
    warning.textContent = err.message;
    host.replaceWith(warning);
  } finally {
    host.setAttribute("aria-busy","false");
  }
}
