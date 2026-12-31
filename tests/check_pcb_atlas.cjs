// Offline browser check. Pass an unused output directory and verified, extracted review directories.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const { pathToFileURL } = require("node:url");

async function check(page, directory, output) {
  const manifest = JSON.parse(fs.readFileSync(path.join(directory, "manifest.json"), "utf8"));
  const b = manifest.board;
  const target = path.join(directory, "review", "逐脚对照.html");
  await page.goto(pathToFileURL(path.join(directory, "先读我.html")).href);
  const usageFiles = await page.locator('a[href$=".csv"][href^="review/"]').evaluateAll(nodes=>nodes.map(n=>n.getAttribute("href")));
  assert.deepEqual(usageFiles,manifest.assembly_plan ? ["review/单板用料.csv","review/表贴候选-BOM.csv","review/表贴候选-坐标.csv"] : []);
  for (const file of usageFiles) assert.ok(fs.statSync(path.join(directory,file)).isFile());
  await page.getByRole("link", { name: /逐脚对照/ }).click();
  assert.equal(page.url(), pathToFileURL(target).href);
  assert.equal(await page.locator("script,iframe,link,img,object,embed").count(), 0);
  assert.equal(await page.locator("defs .track").count(), b.traces);
  assert.equal(await page.locator("defs .via-dot").count(), b.vias);
  assert.equal(await page.locator("defs .pad").count(), b.pads);
  assert.equal(await page.locator("#library a").count(), b.parts);
  assert.equal(await page.locator("#assembly").count(),manifest.assembly_plan ? 1 : 0);
  if (manifest.assembly_plan) {
    await page.locator('nav a[href="#assembly"]').click();
    const rows = await page.locator("#assembly .material").evaluateAll(nodes=>nodes.map(node=>({
      code:node.querySelector("b").textContent,mode:node.dataset.mode,count:Number(node.dataset.count),
      refs:[...node.querySelectorAll("a")].map(link=>{
        const ref=link.textContent;
        const article=document.querySelector(link.getAttribute("href"));
        if (article.querySelector("h1").textContent!==ref ||
           !article.querySelector('a[href$=".png"]') ||
           document.querySelector('defs #board a[aria-label="'+ref+'"]').getAttribute("href")!=="#"+article.id)
          throw Error("incorrect material link "+ref);
        const print=document.getElementById("ink-"+article.id);
        if (!print || !print.querySelector("[data-silk]")) throw Error("missing print "+ref);
        return ref;
      })
    })));
    assert.equal(new Set(rows.flatMap(r=>r.refs)).size,b.parts);
    assert.equal(rows.flatMap(r=>r.refs).length,b.parts);
    assert.equal(rows.length,manifest.materials);
    for (const row of rows) {
      const group=manifest.assembly_plan.groups.find(g=>g.code===row.code);
      assert.deepEqual([row.count,row.refs,row.mode],[group.refs.length,group.refs,group.mode]);
    }
    await page.screenshot({path:output+"-materials.png"});
    await page.locator("#assembly a").first().click();
    assert.equal(await page.locator("article:target h1").textContent(),rows[0].refs[0]);
    if (manifest.assembly_plan.matching) {
      const verified=await page.locator("article .pick-mark").evaluateAll(nodes=>nodes.map(el=>{
        const article=el.closest("article"), ref=article.querySelector("h1").textContent;
        const id=el.dataset.anchor;
        const pad=el.querySelector("circle.target-pad");
        const line=el.querySelector("line.direction");
        const note=article.querySelector(".pick-note");
        if (!id.startsWith(ref+".") || !note.textContent.includes(id+"（") ||
            !note.textContent.includes("极性") || !note.textContent.includes("中心") ||
            line.x2.baseVal.value!==pad.cx.baseVal.value || line.y2.baseVal.value!==pad.cy.baseVal.value)
          throw Error("incorrect reference pad "+id);
        const match=[...article.querySelectorAll(".scene > use")].some(use=>{
          const target=document.querySelector(use.getAttribute("href"));
          return [...target.querySelectorAll("circle.pad")].some(p=>
            p.cx.baseVal.value===pad.cx.baseVal.value && p.cy.baseVal.value===pad.cy.baseVal.value &&
            p.querySelector("title").textContent.startsWith(id+" · "));
        });
        if (!match) throw Error("not an actual pad "+id);
        return ref;
      }));
      assert.deepEqual(verified.sort(),rows.flatMap(r=>r.refs).sort());
      const detail=page.locator("article:target");
      const toggle=detail.locator(".show-pick");
      if(await detail.locator(".magnify").count()) await detail.locator(".magnify").check();
      await page.screenshot({path:output+"-registration.png"});
      await toggle.uncheck();
      assert.ok(!await detail.locator(".pick-mark").isVisible());
      await toggle.check();
      assert.ok(await detail.locator(".pick-mark").isVisible());
      if(await detail.locator(".magnify").count()) await detail.locator(".magnify").uncheck();
    }
    await page.locator('nav a[href="#whole"]').click();
  }
  const ids = await page.locator("[id]").evaluateAll(nodes => nodes.map(n => n.id));
  const refs = await page.locator("[href]").evaluateAll(nodes => nodes.map(n => n.getAttribute("href")));
  assert.equal(new Set(ids).size, ids.length);
  for (const href of new Set(refs)) {
    if (href.startsWith("#")) {
      assert.ok(ids.includes(href.slice(1)), href);
    } else {
      assert.match(href, /^(?:P\d+\.png|layout\.png|\.\.\/先读我\.html)$/);
      assert.ok(fs.statSync(path.join(directory, "review", href)).isFile(), href);
    }
  }
  const board = page.locator("#whole");
  if (manifest.construction && (manifest.format !== "alece.pcb-review/7")) {
    const construction = manifest.construction;
    const mounts = await page.locator("defs #board .mount").evaluateAll(items =>
      items.map(node => [node.cx.baseVal.value, node.cy.baseVal.value, node.r.baseVal.value * 2])
    );
    const expected = Object.entries(construction.mounts_mm).sort().map(([, [x, y, d]]) => [x, b.board_mm[1] - y, d]);
    assert.equal(mounts.length, expected.length);
    for (const [i, actual] of mounts.entries()) {
      assert.ok(actual.every((v, j) => Math.abs(v - expected[i][j]) < .00001));
    }
    const plane = await page.locator("#copper path").evaluateAll(paths =>
      paths.map(node => ({d:node.getAttribute("d"), solid:node.getAttribute("fill") !== "none", length:node.getTotalLength()}))
    );
    assert.ok(plane.every(p => Number.isFinite(p.length) && p.length > 0));
    const solids = plane.filter(p => p.solid);
    assert.equal(solids.length, construction.plane.regions);
    assert.equal(solids.map(p => p.d).join("").split("Z").length - 1, construction.plane.regions + construction.plane.cutouts);
    assert.equal(plane.map(p => p.d).join("").split("A").length - 1, construction.plane.arcs);
    const scene = board.locator("svg.map");
    const before = await scene.screenshot();
    for (const layer of ["top", "bottom", "plane"]) {
      const control = board.locator(".show-" + layer);
      const checked = await control.isChecked();
      assert.equal(checked, layer !== "plane");
      await control.setChecked(!checked);
      const picture = await scene.screenshot({path:output + "-" + layer + ".png"});
      assert.ok(!picture.equals(before), layer + " cannot be toggled");
      await control.setChecked(checked);
      assert.ok((await scene.screenshot()).equals(before), layer + " could not be restored");
    }
  }
  if (manifest.face_view) {
    const actual = await page.locator("defs [data-cam]").evaluateAll(nodes => {
      const counts = {};
      for (const node of nodes) {
        const box = node.getBBox();
        if (!(box.width || box.height) || !Number.isFinite(box.x + box.y)) throw Error("empty artwork");
        counts[node.dataset.cam] = (counts[node.dataset.cam] || 0) + 1;
      }
      return counts;
    });
    for (const [key,value] of Object.entries(manifest.face_view.objects)) assert.equal(actual[key] || 0,value,key);
    const scene = board.locator("svg.map"), before = await scene.screenshot();
    if (manifest.silk) {
      const silk = board.locator(".show-silk");
      assert.equal(await page.locator("defs [data-silk]").count(),
        manifest.silk.designators + manifest.silk.legends);
      assert.equal(await page.locator("use.printed.selected").count(), b.parts);
      const segments = await page.locator("defs [data-silk]").evaluateAll(nodes =>
        nodes.reduce((sum,n) => sum + n.getAttribute("d").split("L").length - 1, 0));
      assert.equal(segments, manifest.silk.strokes);
      assert.ok(await silk.isChecked());
      await silk.uncheck();
      const hidden = await scene.screenshot({path:output + "-no-silk.png"});
      assert.ok(!hidden.equals(before), "GTO words did not disappear");
      await silk.check();
      assert.ok(before.equals(await scene.screenshot()), "GTO overlay was not restored");
    }
    for (const layer of ["cam-copper","cam-mask","cam-paste","cam-holes","flip"]) {
      const control = board.locator("." + layer);
      const was = await control.isChecked();
      await control.setChecked(!was);
      const after = await scene.screenshot({path:output + "-" + layer + ".png"});
      assert.ok(!before.equals(after), layer);
      await control.setChecked(was);
      assert.ok(before.equals(await scene.screenshot()), layer + " restore");
    }
    await board.locator(".show-top").uncheck();
    await board.locator(".show-plane").check();
    await board.locator(".flip").check();
    assert.ok(await board.locator("figcaption .back").isVisible());
    await page.screenshot({path:output + "-reverse.png"});
    await board.locator(".flip").uncheck();
    await board.locator(".show-plane").uncheck();
    await board.locator(".show-top").check();
  }
  if (Object.keys(manifest.usb_projection || {}).length) {
    for (const [net, values] of Object.entries(manifest.usb_projection)) {
      await page.locator('nav [href="#usb"]').click();
      await page.locator("#usb").getByRole("link", {name:net,exact:true}).click();
      const article = page.locator("article:target");
      assert.equal(await article.locator("h1").textContent(), net);
      const text = await article.locator(".coverage").innerText();
      assert.ok(await article.locator(".show-plane").isChecked());
      for (const key of ["hole_margin_mm", "boundary_margin_mm"]) {
        if (key in values) assert.ok(text.includes(values[key] + " mm"));
      }
      const magnifier = article.locator(".magnify");
      if (await magnifier.count()) await magnifier.check();
      await page.screenshot({path:output + "-usb-" + (await article.getAttribute("id")) + ".png"});
      if (manifest.face_view) {
        const url = page.url();
        const map = article.locator(".scene");
        const readFrame = node => {
          const {a,b,c,d,e,f} = node.getScreenCTM();
          return [a,b,c,d,e,f];
        };
        const frame = await map.evaluate(readFrame);
        await article.locator(".cam-mask").check();
        await article.locator(".cam-paste").check();
        await article.locator(".flip").check();
        assert.equal(page.url(), url);
        assert.ok(await article.locator(".show-plane").isChecked());
        assert.ok(await article.locator(".cam-mask").isChecked());
        if (await magnifier.count()) assert.ok(await magnifier.isChecked());
        await map.evaluate((node,v) => {
          const prev = new DOMMatrix(v);
          const m = node.getScreenCTM();
          const box = node.closest("svg").getBoundingClientRect();
          if (Math.abs(prev.a+m.a)>.0001 || Math.abs(prev.d-m.d)>.0001 ||
              Math.abs(prev.b-m.b)>.0001 || Math.abs(prev.c+m.c)>.0001 ||
              Math.abs(prev.e+m.e-box.left-box.right)>.001 || Math.abs(prev.f-m.f)>.001) {
            throw Error("incorrect mirror transform");
          }
        }, frame);
        await page.screenshot({path:output + "-flip-" + (await article.getAttribute("id")) + ".png"});
        await article.locator(".flip").uncheck();
        await article.locator(".cam-mask").uncheck();
        await article.locator(".cam-paste").uncheck();
        assert.deepEqual(await map.evaluate(readFrame),frame);
      }
      if (await magnifier.count()) await magnifier.uncheck();
    }
    await page.locator("nav a").first().click();
  }
  if (manifest.repairs) {
    await page.locator('nav [href="#repairs"]').click();
    const rows = page.locator("#repairs li");
    assert.equal(await rows.count(), manifest.repairs.length);
    await page.screenshot({path:output + "-review.png"});
    if (manifest.part_review?.length) {
      const section = page.locator("#part-review");
      assert.equal(await section.locator("h3").count(), manifest.part_review.length);
      for (const row of manifest.part_review) {
        assert.ok((await section.innerText()).includes(row.ref));
        for (const end of row.terminals) {
          assert.ok((await section.innerText()).includes(end.pin));
          if (end.net) assert.ok((await section.innerText()).includes(end.net));
        }
      }
      await section.scrollIntoViewIfNeeded();
      await page.screenshot({path:output + "-material.png"});
    }
    for (const [i, edit] of manifest.repairs.entries()) {
      const row = rows.nth(i);
      assert.equal(await row.locator("code").textContent(), edit.before);
      assert.ok((await row.innerText()).includes(edit.part));
      assert.ok((await row.innerText()).includes(edit.pads + " 个焊盘"));
      await row.getByRole("link", {name:edit.pin,exact:true}).click();
      assert.equal(await page.locator("article:target h1").textContent(), edit.pin.split(".")[0]);
      assert.equal((await page.locator("article:target li b").allTextContents()).filter(pin => pin === edit.pin).length, 1);
      await page.locator('nav [href="#repairs"]').click();
      if (edit.net !== null) {
        await row.getByRole("link", {name:edit.net,exact:true}).click();
        assert.equal(await page.locator("article:target h1").textContent(), edit.net);
        assert.ok((await page.locator("article:target li b").allTextContents()).includes(edit.pin));
        await page.locator('nav [href="#repairs"]').click();
      }
    }
    await page.locator("nav a").first().click();
  }
  const pad = await page.evaluate(() => {
    const svg = document.querySelector("#whole svg");
    const control = document.querySelector("defs #board a");
    const id = control.querySelector("use").getAttribute("href");
    const circle = document.querySelector(id).querySelector("circle");
    const p = svg.createSVGPoint();
    p.x = circle.cx.baseVal.value;
    p.y = circle.cy.baseVal.value;
    const pt = p.matrixTransform(svg.getScreenCTM());
    return [pt.x, pt.y, control.getAttribute("href")];
  });
  await page.screenshot({ path: output + "-board.png" });
  await page.mouse.click(pad[0], pad[1]);
  await page.waitForURL(url => url.hash === pad[2]);
  assert.equal(new URL(page.url()).hash, pad[2], "clicking an actual pad should select its part");
  await page.locator("nav a").first().click();
  assert.ok(await board.isVisible());
  const targets = await page.locator("#library a,#nets a").evaluateAll(
    nodes => nodes.map(a => [a.getAttribute("href"), a.textContent])
  );
  const sizes = [1366, 768, 390, 320];
  for (const width of sizes) {
    await page.setViewportSize({ width, height: 850 });
    const stats = await page.evaluate(list => {
      const invalid = [];
      let zoomed = 0;
      for (const [id, label] of [["#whole", ""], ...list]) {
        location.hash = id;
        const article = document.querySelector(id);
        const header = article.querySelector("h1");
        if (document.documentElement.scrollWidth > innerWidth + 1 ||
            !article.offsetHeight || (label && label !== header.textContent && !label.startsWith(header.textContent + " · ")) ||
            document.querySelectorAll("article").length !== list.length + 1 ||
            article.querySelector(".map").getBoundingClientRect().width < 200 ||
            (id !== "#whole" && document.querySelector("#whole").offsetHeight)) {
          invalid.push(id);
        }
        const control = article.querySelector(".magnify");
        if (control) {
          const g = article.querySelector(".scene");
          const box = article.querySelector(".map").viewBox.baseVal;
          control.checked = true;
          const matrix = new DOMMatrix(getComputedStyle(g).transform);
          if (matrix.a < 1.25 || matrix.a !== matrix.d) invalid.push(id + " zoom");
          for (const node of g.querySelectorAll(":scope > use:not(.dim,.plane,.cam,.labels,.context), :scope > rect.ring")) {
            const bounds = node.getBBox();
            const near = new DOMPoint(bounds.x, bounds.y).matrixTransform(matrix);
            const far = new DOMPoint(bounds.x + bounds.width, bounds.y + bounds.height).matrixTransform(matrix);
            if (near.x < box.x || near.y < box.y || far.x > box.x + box.width || far.y > box.y + box.height) {
              invalid.push(id + " cropped");
            }
          }
          control.checked = false;
          zoomed++;
        }
      }
      if (!zoomed) invalid.push("no zoomable targets");
      return invalid;
    }, targets);
    assert.deepEqual(stats, [], "bad links or overflow on screen width " + width);
    if (width === 390) {
      await page.locator("#library a").first().click();
      await page.screenshot({ path: output + "-part.png" });
      await page.locator("article:target .magnify + label").click();
      await page.screenshot({ path: output + "-zoom.png" });
    }
    if (width === 1366) {
      await page.locator("#nets a").first().click();
      await page.screenshot({ path: output + "-net.png" });
    }
  }
  const endpoints = await page.locator("#checks .links").evaluateAll(rows =>
    rows.map(row => Array.from(row.children).map(e => Array.from(e.children).map(a => a.textContent)))
  );
  assert.deepEqual(endpoints, manifest.acceptance.map(c => c.terminals.map(t => t.net === null ? [t.pin] : [t.pin, t.net])));
  console.log(manifest.version, b, "links", refs.length, "targets", targets.length, "widths", sizes);
}

(async () => {
  const [out, ...inputs] = process.argv.slice(2);
  assert.ok(inputs.length);
  fs.mkdirSync(out);
  // One software raster tile keeps antialiasing of diagonal tracks identical
  // before and after a full redraw. Compare the restored PNG byte for byte.
  const browser = await chromium.launch({
    channel: "chrome", headless: true,
    args: ["--disable-partial-raster", "--disable-gpu", "--default-tile-width=2048", "--default-tile-height=2048"]
  });
  const errors = [];
  try {
    for (const [n, input] of inputs.entries()) {
      const page = await browser.newPage({viewport:{width:1366,height:850}});
      await page.context().setOffline(true);
      page.setDefaultTimeout(6000);
      page.on("pageerror", e => errors.push(e.message));
      page.on("request", r => { if (!r.url().startsWith("file:")) errors.push(r.url()); });
      await check(page, path.resolve(input), path.join(out, String(n)));
      await page.close();
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
