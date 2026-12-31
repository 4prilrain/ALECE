// Real Chrome and local workbench. Pass actual files through the visible file inputs.
const fs = require("node:fs"), path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const [out, first, second] = process.argv.slice(2);
const receipt = file => path.join(path.dirname(file), "receipt.json");
const hash = file => JSON.parse(fs.readFileSync(receipt(file), "utf8")).sha256;
const target = name => path.join(out,name);

(async () => {
  const browser = await chromium.launch({channel:"chrome",headless:true});
  const page = await browser.newPage({viewport:{width:1366,height:820},acceptDownloads:true});
  const errors = [], calls = [];
  page.setDefaultTimeout(15000);
  page.on("pageerror", e => errors.push(e.message));
  page.on("request", r => {
    const u = new URL(r.url());
    if (u.protocol === "blob:" || u.protocol === "data:") return;
    if (u.hostname !== "127.0.0.1") errors.push(u.hostname);
    if (u.pathname.startsWith("/api/")) calls.push(u.pathname);
  });
  const shot = async name => page.screenshot({path:target(name+".png")});
  const download = async (selector,name) => {
    const [saved] = await Promise.all([page.waitForEvent("download"), page.click(selector)]);
    await saved.saveAs(target(name));
  };
  const check = async ok => {
    const [r] = await Promise.all([
      page.waitForResponse(r=>new URL(r.url()).pathname==="/api/inspect_pcb_packages"),
      page.click("#verifyPackage")
    ]);
    assert.equal(r.ok(),ok);
    const data = await r.json();
    assert.equal(data.status === "verified",ok);
    if (ok) {
      await page.waitForSelector("#saveReceiptCheck");
      assert.equal(data.order_ready,false);
    } else {
      assert.equal(data.packages,undefined);
      await page.getByText(/未能完成核对/).waitFor();
      assert.equal(await page.locator(".verified-package").count(),0);
    }
    return data;
  };
  try {
    await page.goto(process.env.DESK_PAGE);
    await page.check("#welcome input[value=standard]");
    await page.click("#skipModel");
    await page.waitForSelector(".start-sheet");
    await page.fill("#words","保留我的原话");
    await page.click("#openPcbReview");
    await page.click("#modal [data-act=receivePcb]");
    assert.equal(await page.locator("#packageSet2").isVisible(),false);
    await shot("open");
    for (const box of ["#packageZip1","#packageReceipt1","#packageHash1"])
      assert.ok((await page.locator(box).boundingBox()).height>=40);
    await page.setInputFiles("#packageZip1",first);
    await page.click("#verifyPackage");
    await page.getByText(/需要独立回执/).waitFor();
    await page.setInputFiles("#packageReceipt1",receipt(first));
    await page.fill("#packageHash1",hash(second));
    await page.click("#verifyPackage");
    await page.getByText(/粘贴的核验码和回执不一致/).waitFor();
    assert.equal(calls.filter(k=>k.endsWith("inspect_pcb_packages")).length,0);
    await page.fill("#packageHash1","");
    const single = await check(true);
    assert.equal(single.packages.length,1);
    const plan=single.packages[0].assembly_plan;
    if(plan) {
      const content=await page.locator(".verified-package").innerText();
      assert.ok(content.includes([plan.per_board,plan.surface_candidates,plan.confirm].join(" / ")));
      assert.equal(plan.placement_approved,false);
      assert.equal(plan.per_board,plan.surface_candidates+plan.confirm);
      if(plan.matching) {
        assert.equal(plan.matching.direction_verified,false);
        assert.equal(plan.matching.factory_checked,false);
        assert.equal(plan.matching.side_counts.T+plan.matching.side_counts.B,plan.surface_candidates);
        assert.ok(content.includes(plan.matching.span_mm.join(" × ")));
        assert.ok(content.includes("未确认，请核对贴片图"));
      }
      for(const group of plan.groups.filter(g=>g.mode!=="surface"))
        assert.ok(content.includes(group.refs.join(", ")+" · "+group.code));
      await page.getByText("单板用量 / 表贴候选 / 待确认装配",{exact:true}).scrollIntoViewIfNeeded();
      await shot("assembly");
    }
    const edits = single.packages[0].repairs || [];
    const disclosures = page.locator(".pin-repairs");
    assert.equal(await disclosures.count(), edits.length ? 1 : 0);
    if (edits.length) {
      await disclosures.locator("summary").click();
      const text = await disclosures.innerText();
      for (const edit of edits) {
        assert.ok(text.includes(edit.pin + " · " + edit.part));
        assert.ok(text.includes(edit.before + " → " + (edit.net ?? "无外接网络")));
      }
      await disclosures.scrollIntoViewIfNeeded();
      await shot("model-edits");
      await disclosures.locator("summary").click();
    }
    assert.equal(single.packages[0].receipt.sha256,hash(first));
    assert.ok(single.reopen_ticket);
    if (single.atlas) await download("#saveAtlas","atlas.html");
    assert.ok(await page.locator("#reopenPackage").isDisabled());
    await page.check("#trustPcb");
    assert.ok(await page.locator("#reopenPackage").isEnabled());
    await page.uncheck("#trustPcb");
    assert.ok(await page.locator("#reopenPackage").isDisabled());
    await shot("single");
    await page.check("#comparePackages");
    assert.equal(await page.locator(".verified-package").count(),0);
    assert.equal(await page.locator("#trustPcb").count(),0);
    await page.setInputFiles("#packageZip2",second);
    await shot("pair");
    await page.fill("#packageHash2",hash(first));
    const failed = await check(false);
    assert.match(failed.error,/第二份资料.*回执不符/);
    await shot("mismatch");
    await page.fill("#packageHash2",hash(second).toUpperCase());
    const pair = await check(true);
    assert.equal(pair.packages.length,2);
    assert.equal(await page.locator("#reopenPackage").count(),0);
    assert.equal(pair.reopen_ticket,undefined);
    assert.equal(pair.atlas,undefined);
    assert.equal(await page.locator("#saveAtlas").count(),0);
    assert.equal(pair.difference.json.before.sha256,hash(first));
    assert.equal(pair.difference.json.after.sha256,hash(second));
    for (const width of [1366,768,390,320]) {
      await page.setViewportSize({width,height:840});
      const dims = await page.locator("#modal").evaluate(e=>[e.clientWidth,e.scrollWidth,e.getBoundingClientRect().right,innerWidth]);
      console.log("display",width,dims);
      assert.ok(dims[1] <= dims[0]+1 && dims[2]<=dims[3]+1);
      await page.locator("#saveDiff").scrollIntoViewIfNeeded();
      await shot("compare-"+width);
    }
    await download("#saveDiff","difference.html");
    await download("#saveDiffJSON","difference.json");
    await download("#saveReceiptCheck","summary.json");
    await page.uncheck("#comparePackages");
    assert.equal(await page.locator("#saveDiff").count(),0);
    assert.equal(await page.locator("#packageSet2").isVisible(),false);
    const oneAgain = await check(true);
    assert.deepEqual(oneAgain.packages,single.packages);
    assert.notEqual(oneAgain.reopen_ticket,single.reopen_ticket);
    assert.equal(oneAgain.difference,undefined);
    await page.check("#trustPcb");
    const wrong = JSON.parse(fs.readFileSync(receipt(first),"utf8"));
    wrong.version = "0".repeat(64);
    await page.setInputFiles("#packageReceipt1",{
      name:"receipt.json", mimeType:"application/json", buffer:Buffer.from(JSON.stringify(wrong))
    });
    assert.equal(await page.locator("#trustPcb").count(),0);
    const badVersion = await check(false);
    assert.match(badVersion.error,/回执信息不一致/);
    assert.equal(await page.locator("#reopenPackage").count(),0);
    await page.setInputFiles("#packageReceipt1",[]);
    await page.fill("#packageHash1",hash(first).toUpperCase());
    const hashOnly = await check(true);
    assert.deepEqual(hashOnly.packages,single.packages);
    await download("#saveReceiptCheck","single.json");
    await page.check("#trustPcb");
    await page.setViewportSize({width:1366,height:800});
    await Promise.all([
      page.waitForResponse(r=>new URL(r.url()).pathname==="/api/discard_received_pcb"),
      page.click("#modal [data-act=close]")
    ]);
    await page.click("#openPcbReview");
    await page.click("#modal [data-act=receivePcb]");
    assert.equal(await page.locator("#trustPcb").count(),0);
    assert.equal(await page.inputValue("#packageHash1"),"");
    assert.equal(await page.inputValue("#packageZip1"),"");
    await page.click("#modal [data-act=close]");
    assert.equal(await page.inputValue("#words"),"保留我的原话");
    assert.deepEqual(errors,[]);
    assert.equal(calls.filter(k=>k.endsWith("inspect_pcb_packages")).length,6);
    assert.ok(!calls.some(p=>/preview|design|start|prepare|rebuild|export|reopen_received/.test(p)));
    console.log("Single, mismatch, two-file check, downloads",pair.difference.summary);
  } catch(e) {
    await shot("failure");
    console.error(e.message.replace(/https?:\/\/127[.]0[.]0[.]1:\d+\/\S+/g,"[local]"));
    process.exitCode = 1;
  } finally {
    fs.writeFileSync(target("requests.json"),JSON.stringify({calls,errors},null,2),{flag:"wx"});
    await browser.close();
  }
})().catch(e=>{console.error(e.message);process.exitCode=1});
