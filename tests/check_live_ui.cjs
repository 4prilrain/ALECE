"use strict";
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");

(async () => {
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1260,height:800}});
    page.setDefaultTimeout(6000);
    const errors = [], posts = [];
    page.on("pageerror", e=>errors.push(e.message));
    page.on("request", r=>{if(r.method()==="POST")posts.push(new URL(r.url()).pathname);});
    const shot = name=>process.env.LIVE_SCREEN && page.screenshot({path:path.join(process.env.LIVE_SCREEN,name+".png")});
    const phase = name=>page.waitForSelector('#liveState[data-phase="'+name+'"]');
    const control = name=>page.click('[data-live="'+name+'"]');
    const fits = async () => assert(await page.evaluate(()=>
      ["body",".topbar","#liveDesk","#liveActions","#agent","#log"].every(s=>{
        const r=document.querySelector(s);
        return r.scrollWidth<=r.clientWidth+1;
      })));
    await page.goto(process.env.DESK_PAGE);
    await phase("drawing");
    const longQuestion = "请保留我的输入。".repeat(120) + "结束";
    await page.fill("#liveWords",longQuestion);
    await page.waitForSelector('#drawingOperation:has-text("摆放封装 R7")');
    await page.click("#viewLCEDA");
    assert(await page.isHidden("#stage"));
    assert(await page.isHidden("#library"));
    await page.setViewportSize({width:430,height:705});
    await fits();
    assert.equal(await page.inputValue("#liveWords"),longQuestion);
    await page.fill("#liveWords","进度");
    await page.press("#liveWords","Enter");
    await page.waitForSelector('#liveMessages:has-text("摆放封装 R7")');
    await shot("live-running");
    await page.fill("#liveWords","我来接管");
    await page.press("#liveWords","Enter");
    await phase("paused");
    await control("scan");
    await phase("review");
    assert.match(await page.innerText(".edit-report"), /R7.*7\.62.*9\.14/);
    await shot("live-review");
    await page.setViewportSize({width:350,height:485});
    await fits();
    await control("stop");
    await control("back");
    await page.reload();
    await phase("review");
    assert(await page.isHidden("#stage"));
    await control("resume");
    await phase("ready");
    await page.setViewportSize({width:1260,height:800});
    await page.click("#chatOnly");
    assert(await page.isVisible("#stage"));
    await fits();
    await shot("live-ready");
    await control("close");
    await phase("verifying");
    assert.equal(posts.filter(p=>p==="/api/drawing_control").length,4);
    assert(!posts.some(p=>["/api/start","/api/preview","/api/drawing_question"].includes(p)));
    assert.deepEqual(errors,[]);
    console.log("Live workbench UI passed with synthetic positions and local commands.");
  } finally { await browser.close(); }
})().catch(err=>{console.error(err.message);process.exitCode=1;});
