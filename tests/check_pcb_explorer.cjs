// Exercise real, sealed LCEDA packages. No simulated model, editor or HTTP response.
const {chromium} = require("playwright");
const fs = require("node:fs"), path = require("node:path"), assert = require("node:assert/strict");
const [folder, name, source] = process.argv.slice(2);
const {expected, edits, transfer, retained, reuse, actions, nativeFormat} = JSON.parse(fs.readFileSync(source, "utf8"));
const file = n => path.join(folder,n);
const record = JSON.parse(fs.readFileSync(file("manifest.json"),"utf8"));
(async () => {
  const size = {width:1600,height:900};
  const browser = await chromium.launch({channel:"chrome",headless:true,
    args:["--disable-partial-raster","--disable-gpu","--default-tile-width=2048","--default-tile-height=2048"]});
  const context = await browser.newContext({viewport:size,
    ...(process.env.ALECE_TEST_RECORD==="1" ? {recordVideo:{dir:folder,size}} : {})});
  const p = await context.newPage(), errors = [], ops = [], start = Date.now();
  p.setDefaultTimeout(25000);
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",m=>{if(m.type()==="error") errors.push(m.text().slice(0,150));});
  p.on("request",r=>{
    const url = new URL(r.url());
    if(url.protocol==="data:") return;
    if (url.hostname!=="127.0.0.1") errors.push("unexpected request");
    if (url.pathname.startsWith("/api/")) ops.push(url.pathname.slice(5));
  });
  const shot = async label=>{
    fs.appendFileSync(file("events.jsonl"),JSON.stringify({ms:Date.now()-start,event:label})+"\n");
    if(process.env.ALECE_TEST_RECORD==="1") await p.waitForTimeout(2200);
    await p.screenshot({path:file(label+".png")});
  };
  try {
    await p.goto(process.env.DESK_PAGE);
    await p.waitForSelector(".start-sheet");
    await p.locator('#projects [data-act=open][data-value="'+name+'"]').click();
    await p.locator("#studyPreview").evaluate(img=>img.decode());
    const art = p.locator("#pinViewer");
    const pageButton = i=>p.locator('[data-act=studyPage][data-value="'+i+'"]');
    assert.equal(await pageButton(0).getAttribute("aria-pressed"),"true");
    assert.ok((await p.locator("#studyPreview").boundingBox()).y < size.height-150);
    assert.ok((await p.locator(".pcb-package").innerText()).includes("逐脚对照"));
    const strictView = p.locator("#manufacturingReview .native-format");
    assert.equal(await strictView.count(),nativeFormat ? 1 : 0);
    if (nativeFormat) {
      await strictView.locator(":scope > summary").click();
      const text = await strictView.innerText();
      const result = {errors:"未通过",passed:"通过",incomplete:"未完成"}[nativeFormat.status];
      assert.ok(text.includes("原生格式校验"+result));
      assert.ok(text.includes(nativeFormat.error+" 个错误"));
      assert.equal(Object.values(nativeFormat.groups).reduce((a,b)=>a+b,0),nativeFormat.error);
      assert.equal(nativeFormat.groups.via_readback || 0,nativeFormat.vias.length);
      if (nativeFormat.vias.length) {
        await strictView.locator("details summary").click();
        const lines = await strictView.locator("details").innerText();
        for (const via of nativeFormat.vias) assert.ok(lines.includes(via.ref+" · "+via.net+" · PCB1.epcb2 #"+via.line));
        await strictView.locator("details summary").click();
      }
      for (const name of Object.keys(nativeFormat.files)) assert.ok(text.includes(name.split("/").pop()));
      await shot("format-report");
      await strictView.locator(":scope > summary").click();
    }
    const holeView = p.locator("#manufacturingReview .hole-review");
    const holes = record.hole_process;
    assert.equal(await holeView.count(), holes ? 1 : 0);
    if (holes) {
      await holeView.locator("summary").click();
      const text = await holeView.innerText();
      for (const term of [holes.vias.length+" 个过孔",holes.slots.length+" 个金属化槽","钻孔定位.svg","厂方尚未确认"])
        assert.ok(text.includes(term),term);
      if (holes.ink_included === false) {
        const edge = Math.min(...Object.values(holes.copper_edge_mm).flatMap(side=>Object.values(side)));
        assert.ok(text.includes("孔内不塞油") && text.includes(edge+" mm"));
        if (holes.vias.length) {
          assert.ok(text.includes(holes.vias.filter(v=>v.land_gap_review).length+" 个过孔的铜环"));
          assert.ok(text.includes(holes.vias.filter(v=>v.bore_gap_review).length+" 个过孔的孔边"));
        }
      }
      assert.equal(text.includes("焊环低于"),holes.slots.some(s=>s.ring_review));
      assert.equal(text.includes("可能碰到阻焊开窗"),holes.vias.some(v=>v.ring_review.length));
      await shot("drill-review");
      await holeView.locator("summary").click();
    }
    const processView = p.locator("#manufacturingReview .smt-review");
    assert.equal(await processView.count(), record.smt_process ? 1 : 0);
    if (record.smt_process) {
      await processView.locator("summary").click();
      const text = await processView.innerText();
      for (const term of ["待厂方确认","经济型","标准型","工艺边","光点",
          ...Object.keys(record.smt_process.near_edge_mm)]) assert.ok(text.includes(term),term);
      if (record.smt_process.precision) {
        for (const term of ["250–260 ℃","0402","0.35 mm","0.5 mm"]) assert.ok(text.includes(term),term);
      }
      await shot("smt-review");
      await processView.locator("summary").click();
      await p.locator("#studyPreview").scrollIntoViewIfNeeded();
    }
    const photo = p.locator("#studyPreview");
    const pane = p.locator(".native-preview");
    const checkFit = async () => {
      const m = await photo.evaluate(img => {
        const r = img.getBoundingClientRect(), parent = img.parentNode.getBoundingClientRect();
        return [r.width,r.height,parent.width,parent.height,img.naturalWidth,img.naturalHeight];
      });
      assert.ok(m[0] <= m[2]+1 && m[1] <= m[3]+1, "native image clipped "+m);
      assert.ok(Math.abs(m[0]*m[5]/m[4]-m[1])<1,"native aspect ratio "+m);
      assert.equal(await p.locator(".native-tools output").innerText(),"100%");
    };
    await checkFit();
    await shot("result");
    await photo.scrollIntoViewIfNeeded();
    const first = await photo.boundingBox();
    const point = {x:first.x+first.width*.56,y:first.y+first.height*.62};
    await p.mouse.click(point.x,point.y);
    const zoomed = await photo.boundingBox();
    assert.ok(Math.abs(zoomed.width/first.width-2)<.01);
    assert.ok(Math.abs(zoomed.y+zoomed.height*.62-point.y)<2,"vertical focus changed");
    assert.equal(await p.locator(".native-tools output").innerText(),"200%");
    await p.mouse.move(point.x,point.y);
    await p.mouse.down();
    await p.mouse.move(point.x,point.y-47,{steps:5});
    await p.mouse.up();
    assert.ok(Math.abs((await photo.boundingBox()).y-zoomed.y+47)<2,"pan did not follow pointer");
    await pane.press("+");
    assert.equal(await p.locator(".native-tools output").innerText(),"250%");
    await pane.press("ArrowDown");
    await pane.press("0");
    await checkFit();
    await p.locator(".native-tools [data-value='1.25']").click();
    assert.equal(await p.locator(".native-tools output").innerText(),"125%");
    const transferLog = p.locator("#manufacturingReview .transfer-review");
    if(transfer !== null || retained || reuse) {
      await transferLog.locator("summary").click();
      const description = await transferLog.innerText();
      assert.ok(description.includes(record.board.pads+" 个焊盘"));
      if(retained || reuse) {
        assert.ok(description.includes("未重新导入") && !description.includes("导入用时"));
        if (reuse) assert.ok(description.includes("回读 2 次") && description.includes("沿用原板"));
      } else {
        assert.ok(description.includes("回读 "+(transfer===true ? 1 : 2)+" 次"));
        assert.equal(description.includes("未重复导入"),transfer!==true);
        assert.equal(description.includes("返回 false"),transfer===false);
      }
      await transferLog.evaluate(node=>node.scrollIntoView({block:"center"}));
      await shot("transfer");
      await transferLog.locator("summary").click();
    } else assert.equal(await transferLog.count(),0);
    await pageButton(1).click();
    await p.locator("#studyPreview").evaluate(img=>img.decode());
    await checkFit();
    assert.match(await p.locator(".native-tools .preview-name").innerText(),/1/);
    const sheet = await p.locator("#studyPreview").getAttribute("src");
    assert.equal(await pageButton(1).getAttribute("aria-pressed"),"true");
    await shot("schematic");
    await pageButton(0).click();
    await p.click('[data-act=pcbExplorer]');
    await p.locator("#pinViewer[aria-busy=false],.pin-dialog [role=alert]").first().waitFor();
    assert.equal(await p.locator(".pin-dialog [role=alert]").count(),0,await p.locator("#modal").innerText());
    const active = art.locator("article.active");
    assert.equal(await active.getAttribute("id"),"whole");
    const b = record.board;
    for(const [key,value] of Object.entries({".track":b.traces,".pad":b.pads,".via-dot":b.vias}))
      assert.equal(await art.locator("defs "+key).count(),value);
    assert.equal(await art.locator("#library .tags a").count(),b.parts);
    if (record.silk) {
      assert.equal(await art.locator("defs [data-silk]").count(),record.silk.designators+record.silk.legends);
      assert.ok((await active.innerText()).includes(String(record.silk.min_opening_gap_mm)));
      const scene=active.locator("svg.map"), before=await scene.screenshot();
      await active.locator(".show-silk").uncheck();
      assert.ok(!before.equals(await scene.screenshot()));
      await active.locator(".show-silk").check();
      assert.ok(before.equals(await scene.screenshot()));
    }
    const nav = target=>art.locator('nav a[href="#'+target+'"]');
    const back = art.locator("nav button");
    await shot("whole");
    const handle = active.locator(".tags a").filter({hasText:"操作键"}).first();
    const ref = (await handle.textContent()).split(" ")[1];
    const overlay=active.locator(".controls-map"), toggle=active.locator(".show-controls");
    const panel=art.locator("#whole .action-sheet");
    assert.equal(await panel.count(),actions ? 1 : 0);
    if (actions) {
      const key=k=>panel.locator('[data-key="'+k+'"]');
      const ids=Object.keys(actions.inputs);
      const lit=async()=>await overlay.locator(".action-lamp.lit").evaluateAll(rows=>rows.map(r=>r.dataset.lamp).sort());
      await panel.locator("summary").click();
      await art.locator(".controls-map.checking-actions").waitFor();
      assert.deepEqual(await panel.locator("[data-key]").evaluateAll(rows=>rows.map(b=>b.dataset.key)),ids);
      assert.deepEqual(await lit(),[]);
      await key(ref).click();
      const path=panel.locator(".action-path").first().locator("a");
      const row=actions.inputs[ref];
      assert.deepEqual(await path.allTextContents(),[
        ref+"."+row.pads.join("/"),...(row.series ? [row.contact,row.series] : []),row.net,row.pin]);
      if (!actions.states) {
        assert.equal(await panel.locator(".advance").count(),0);
        assert.equal(await panel.locator(".action-path").count(),1);
        await key(ids.at(-1)).click();
        assert.equal(await path.last().textContent(),actions.inputs[ids.at(-1)].pin);
        await key(ref).click();
      } else {
        const event=actions.states[0].events.find(e=>e.key===ref && e.edge==="press");
        const first=actions.states[event?.target ?? 0];
        assert.deepEqual(await lit(),first.lit.slice().sort());
        await shot("key-press");
        if (first.after_ms) {
          await key(ref).click();
          const next=panel.locator(".advance");
          const release=first.events.find(e=>e.key===ref && e.edge==="release");
          const current=actions.states[release?.target ?? event.target];
          if (current.after_ms) {
            await next.click();
            assert.deepEqual(await lit(),actions.states[current.target].lit.slice().sort());
            await shot("key-timeout");
          }
        }
        if (record.panel.lamp_pairs) {
          assert.equal(actions.mode,"combined");
          await panel.locator(".hold-all").click();
          assert.deepEqual(await lit(),Object.keys(actions.outputs).sort());
          assert.ok(await panel.locator(".hold-all").isDisabled());
          await shot("key-both");
          await key(ref).click();
          assert.deepEqual(await lit(),ids.slice(1).map(k=>record.panel.lamp_pairs[k].lamp).sort());
          await shot("key-release");
          await panel.locator(".release-all").click();
          assert.deepEqual(await lit(),[]);
        }
        await panel.locator(".reset-actions").click();
        assert.deepEqual(await lit(),[]);
        assert.equal(await panel.locator('[aria-pressed=true]').count(),0);
        assert.ok(!await panel.locator(".advance").isVisible());
      }
      await shot("input-trace");
      await path.last().click();
      assert.equal(await active.locator("h1").textContent(),row.pin.split(".")[0]);
      await back.click();
      assert.ok(await panel.locator(".action-status").isVisible());
      await panel.locator("summary").click();
    }
    assert.equal(await overlay.locator(".maintenance").count(),record.panel.recessed);
    assert.equal(await overlay.locator(".operator").count(),record.panel.controls);
    assert.ok(await overlay.locator(".operator text").evaluateAll(labels=>
      labels.every(node=>getComputedStyle(node).fill==="rgb(121, 244, 198)")));
    assert.equal(await overlay.locator(".indicator").count(),Object.keys(record.panel.lamp_pairs||{}).length);
    assert.equal(await overlay.locator(".plug").count(),Object.keys(record.ports).length);
    for (const [label,key] of Object.entries(record.panel.reserved)) {
      const rect=overlay.locator('a[data-control="'+label+'"] rect');
      const [x,y,w,h] = await rect.evaluate(node=>["x","y","width","height"].map(n=>Number(node.getAttribute(n))));
      const [u,v] = record.panel.centres_mm[label];
      assert.deepEqual([w,h],key.size_mm);
      assert.ok(Math.abs(x+w/2-u)<1e-6 && Math.abs(y+h/2+v-b.board_mm[1])<1e-6);
    }
    for (const [label,port] of Object.entries(record.ports)) {
      const path=overlay.locator('a[data-control="'+label+'"] path');
      const [x,y] = await path.evaluate(node=>{
        const xy=node.getPointAtLength(1.4+Number(node.getAttribute("d").split(" ")[4]));
        const pt=xy.matrixTransform(node.transform.baseVal.consolidate().matrix);
        return [pt.x,pt.y];
      });
      assert.ok(Math.abs(x-port.origin_mm[0])<.001 && Math.abs(y+port.origin_mm[1]-b.board_mm[1])<.001);
    }
    await toggle.uncheck();
    assert.ok(!await overlay.isVisible());
    await shot("copper");
    await toggle.check();
    if(record.face_view) {
      await active.locator(".show-top").uncheck();
      assert.ok(!await overlay.isVisible());
      await active.locator(".show-top").check();
      await active.locator(".flip").check();
      await shot("controls-back");
      await active.locator(".flip").uncheck();
    }
    await overlay.locator('a[data-control="'+ref+'"] rect').click();
    assert.equal(await active.locator("h1").textContent(),ref);
    await back.click();
    await toggle.uncheck();
    const location = p.url();
    const xy = await art.evaluate((el,label)=>{
      const tree = el.shadowRoot;
      const svg = tree.querySelector("#whole svg");
      const pad = [...tree.querySelectorAll("defs #board a")].find(a=>a.getAttribute("aria-label")===label);
      const circle = tree.querySelector(pad.querySelector("use").getAttribute("href")+" circle");
      const pt = new DOMPoint(circle.cx.baseVal.value,circle.cy.baseVal.value).matrixTransform(svg.getScreenCTM());
      return [pt.x,pt.y];
    },ref);
    await p.mouse.click(...xy);
    assert.equal(await active.locator("h1").textContent(),ref,"click on a real PCB pad");
    assert.equal(p.url(),location);
    await back.click();
    await toggle.check();
    await handle.click();
    assert.equal(await active.locator("h1").textContent(),ref);
    await active.locator(".magnify").check();
    assert.notEqual(await active.locator(".scene").evaluate(el=>getComputedStyle(el).transform),"none");
    await shot("part");
    const link = active.locator(".entries a").filter({hasNotText:/^(GND|VSS)$/i}).first();
    const net = await link.textContent();
    await link.click();
    assert.equal(await active.locator("h1").textContent(),net);
    assert.ok((await active.locator(".entries").innerText()).includes(ref+"."));
    await shot("net");
    if (record.face_view) {
      await active.locator(".cam-mask").check();
      await active.locator(".flip").check();
      assert.ok(await active.locator("figcaption .back").isVisible());
      await shot("flip");
    }
    await back.click();
    assert.equal(await active.locator("h1").textContent(),ref);
    assert.ok(await active.locator(".magnify").isChecked());
    await active.locator("a[href$='.png']").first().click();
    await art.locator(".picture img").evaluate(img=>img.decode());
    await shot("part-sheet");
    await back.click();
    await nav("whole").click();
    await active.locator('a[href="P1.png"]').click();
    assert.equal(await art.locator(".picture img").getAttribute("src"),sheet);
    await nav("library").click();
    const search = art.locator("#library input");
    await search.fill("never-a-part");
    assert.equal(await art.locator("#library .tags a:visible").count(),0);
    await search.fill(ref.toLowerCase());
    await search.press("Enter");
    assert.equal(await active.locator("h1").textContent(),ref);
    await nav("nets").click();
    await art.locator("#nets input").fill(net);
    await art.locator("#nets input").press("Enter");
    assert.equal(await active.locator("h1").textContent(),net);
    assert.equal(await nav("smt").count(),record.smt_process?.precision ? 1 : 0);
    if (record.smt_process?.precision) {
      await nav("smt").click();
      const processInfo = art.locator("#smt");
      const details = await processInfo.innerText();
      for (const term of ["经济型","标准型","光点","回流","中心距",...Object.keys(record.smt_process.precision)])
        assert.ok(details.includes(term),term);
      const chips = processInfo.locator(".entries .links .chip");
      const labels = await chips.evaluateAll(items=>items.map(item=>{
        const range = document.createRange();
        range.selectNodeContents(item);
        const row = item.closest("li").getBoundingClientRect();
        const box = item.getBoundingClientRect();
        return {ref:item.textContent,lines:range.getClientRects().length,
          fits:box.left>=row.left-1 && box.right<=row.right+1};
      }));
      assert.deepEqual(labels.map(v=>v.ref).sort(),
        Object.values(record.smt_process.precision).flatMap(v=>v.refs).sort());
      for (const label of labels) {
        assert.equal(label.lines,1,label.ref);
        assert.ok(label.fits,label.ref);
      }
      await shot("smt-parts");
      const entry = Object.values(record.smt_process.precision)[0];
      if (entry) {
        const target = entry.refs[0];
        await processInfo.getByRole("link",{name:target,exact:true}).click();
        assert.equal(await active.locator("h1").textContent(),target);
        await back.click();
        assert.equal(await nav("smt").getAttribute("aria-current"),"location");
      }
    }
    assert.equal(await nav("assembly").count(), record.assembly_plan ? 1 : 0);
    if (record.assembly_plan) {
      const plan = record.assembly_plan;
      const list = art.locator("#assembly");
      await nav("assembly").click();
      const input = list.getByRole("spinbutton", {name:"计划板数"});
      const summary = list.getByRole("status");
      const rows = list.locator(".material");
      assert.equal(await rows.count(),plan.groups.length);
      assert.equal(await rows.locator("a").count(),b.parts);
      const totals = new Map(plan.groups.map(g=>[g.code,g.refs.length]));
      const entries = await rows.evaluateAll(nodes=>nodes.map(el=>({
        code:el.querySelector("b").textContent, mode:el.dataset.mode,
        count:Number(el.dataset.count), refs:[...el.querySelectorAll("a")].map(a=>a.textContent)
      })));
      for (const row of entries) {
        const group=plan.groups.find(g=>g.code===row.code);
        assert.deepEqual([row.mode,row.refs,row.count],[group.mode,group.refs,group.refs.length]);
      }
      assert.equal(new Set(entries.flatMap(row=>row.refs)).size,b.parts);
      assert.equal(await input.inputValue(),"1");
      for (const n of [1,5,999999]) {
        await input.fill(String(n));
        assert.equal(await summary.innerText(),"共 "+n*b.parts+" 件，表贴候选 "+n*record.assembly.surface+
          " 件，另有 "+n*(record.assembly.through+record.assembly.mixed)+" 件待确认装配");
        assert.deepEqual(await rows.locator(".batch").allTextContents(),
          entries.map(row=>n===1 ? "" : "合计 "+n*totals.get(row.code)+" 件"));
      }
      for (const value of ["","0","-1","1.5","1000000"]) {
        await input.fill("5");
        await input.fill(value);
        assert.ok((await summary.innerText()).includes("整数"));
        assert.ok((await rows.locator(".batch").allTextContents()).every(text=>!text));
      }
      await input.fill("5");
      await shot("materials");
      const target=list.getByRole("link",{name:ref,exact:true});
      await target.click();
      assert.equal(await active.locator("h1").textContent(),ref);
      if (plan.matching) {
        const marker=active.locator(".pick-mark"), pick=active.locator(".show-pick");
        assert.equal(await art.locator(".pick-mark").count(),record.board.parts);
        assert.ok((await marker.getAttribute("data-anchor")).startsWith(ref+"."));
        assert.ok(await marker.isVisible());
        await pick.uncheck();
        assert.ok(!await marker.isVisible());
        await pick.check();
        await active.locator(".show-top").uncheck();
        assert.ok(!await marker.isVisible());
        await active.locator(".show-top").check();
        assert.ok(await marker.isVisible());
        await active.locator(".magnify").check();
        await shot("reference");
        await active.locator(".flip").check();
        assert.ok(await marker.isVisible());
        await shot("reference-back");
        await active.locator(".flip").uncheck();
      }
      await active.getByRole("link",{name:net,exact:true}).first().click();
      assert.equal(await active.locator("h1").textContent(),net);
      await back.click();
      await active.locator("a[href$='.png']").first().click();
      await art.locator(".picture img").evaluate(node=>node.decode());
      await back.click();
      await back.click();
      assert.equal(await nav("assembly").getAttribute("aria-current"),"location");
      assert.equal(await input.inputValue(),"5");
    }
    if (record.repairs || record.part_review) {
      await nav("repairs").click();
      await shot("repairs");
    }
    await nav("checks").click();
    await shot("checks");
    const cards = art.locator("#checks .check-card");
    assert.equal(await cards.count(),expected.length);
    if (expected.length) {
      const intro = await art.locator("#checks > p").textContent();
      assert.ok(intro.includes(b.board_mm.join(" × ")+" mm") && intro.includes(record.process.nominal_mm+" mm"));
      assert.deepEqual(await art.locator(".revision-text").allTextContents(),edits);
      for (const [i,[quote,goal,evidence,extra,origin]] of expected.entries()) {
        const card=cards.nth(i), row=record.acceptance[i];
        assert.equal(await card.getAttribute("id"),"check-"+row.check);
        assert.ok((await card.locator("h3").textContent()).includes(origin));
        assert.deepEqual(await card.locator(".source-quote").allTextContents(),quote ? ["“"+quote+"”"] : []);
        assert.deepEqual(await card.locator(".extra").allTextContents(),extra ? ["未实现的附加设想　"+extra] : []);
        assert.ok((await card.locator(".check-goal").textContent()).endsWith(goal));
        assert.ok(!await card.locator(".assessment").isVisible());
        assert.equal(await card.locator(".assessment").textContent(),evidence);
        assert.deepEqual(await card.locator(".links a").allTextContents(),
          row.terminals.flatMap(t=>[t.pin,...(t.net===null ? [] : [t.net])]));
      }
      const traced=expected.findIndex(x=>x[0]);
      assert.ok(traced>=0);
      const card=cards.nth(traced), item=record.acceptance[traced];
      await card.locator("summary").click();
      assert.ok(await card.locator(".assessment").isVisible());
      await shot("assessment");
      await card.locator(".links a").first().click();
      assert.equal(await active.locator("h1").textContent(),item.terminals[0].pin.split(".")[0]);
      const related=active.locator('.related-checks a[href="#check-'+item.check+'"]');
      assert.ok((await related.textContent()).includes(expected[traced][0]));
      await related.click();
      assert.equal(await nav("checks").getAttribute("aria-current"),"location");
      assert.ok(await card.evaluate(el=>el.getRootNode().activeElement===el));
      await shot("trace");
      await back.click();
      assert.equal(await active.locator("h1").textContent(),item.terminals[0].pin.split(".")[0]);
    }
    for(const width of [1366,790,390,320]) {
      await p.setViewportSize({width,height:820});
      await nav("checks").click();
      assert.ok(await art.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
      if (width===320) await shot("checks320");
      if (record.assembly_plan) {
        await nav("assembly").click();
        assert.ok(await art.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        assert.ok(await art.locator("#assembly .material").evaluateAll(rows=>
          rows.every(el=>el.scrollWidth<=el.clientWidth+1)));
        if (width===320) await shot("materials320");
      }
      await nav("whole").click();
      if (actions) {
        await panel.locator("summary").click();
        assert.ok(await art.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        if (width===320) await shot("input-trace320");
        await panel.locator("summary").click();
        await nav("whole").click();
      }
      const shape=await art.evaluate(el=>[el.scrollWidth,el.clientWidth,el.getBoundingClientRect().right,innerWidth]);
      console.log("width",width,shape);
      assert.ok(shape[0]<=shape[1]+1 && shape[2]<=shape[3]+1);
      assert.ok(await active.locator("figure input").evaluateAll(inputs=>inputs.every(el=>{
        const a=el.getBoundingClientRect(), b=el.nextElementSibling.getBoundingClientRect();
        return Math.abs((a.top+a.bottom)-(b.top+b.bottom))<3 && a.right<=b.left;
      })), "A layer switch and its label must stay together at "+width+"px");
      await shot("whole"+width);
    }
    await p.setViewportSize(size);
    await p.locator('#modal [data-act="close"]').click();
    assert.equal(await art.count(),0);
    await p.click('[data-act=studyDetails]');
    assert.ok((await p.locator("#manufacturingReview").boundingBox()).y<size.height);
    assert.equal(await p.locator("[data-act=pcbPackage]").count(),1);
    await shot("package");
    assert.equal(ops.filter(s=>s==="pcb_explorer").length,1);
    assert.ok(!ops.some(s=>/preview|plan_design|reopen|start|prepare|rebuild|export/.test(s)));
    assert.deepEqual(errors,[]);
    console.log("Confirmed physical route, unchanged version",ref,net,record.version);
  }catch(e){
    await shot("failure");
    console.error(e.stack.replace(/https?:\/\/127[.]0[.]0[.]1:\d+\/\S+/g,"[local]"),errors);
    process.exitCode=1;
  }finally{
    fs.writeFileSync(file("ops.json"),JSON.stringify({ops,errors},null,2),{flag:"wx"});
    await context.close();
    await browser.close();
  }
})().catch(e=>{console.error(e.message);process.exitCode=1;});
