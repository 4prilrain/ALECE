const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const diag = require("./ui_diagnostics.cjs");
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const p = await browser.newPage({ viewport: { width: 1120, height: 770 } });
    diag.watch(p);
    p.setDefaultTimeout(5000);
    const errors = [];
    p.on("pageerror", e => errors.push(e.message));
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector("#welcome", { timeout: 30000 });
    assert(await p.isDisabled("#skipModel"));
    assert(await p.isDisabled("#addModel"));
    const pick = id => p.check(`#welcome input[value=${id}]`);
    assert.equal(await p.locator("#welcome input").first().getAttribute("value"), "standard");
    assert.doesNotMatch(await p.innerText("#welcome"), /教学|边做边学/);
    for (const [id, label] of Object.entries({standard: "常规模式", pro: "专业模式", super: "超能模式", tune: "微调模式"})) {
      await pick(id);
      assert.equal(await p.innerText(".welcome-match b"), label);
    }
    if (process.env.WELCOME_SCREEN) await p.screenshot({path: process.env.WELCOME_SCREEN});
    await p.click("#addModel");
    await p.waitForSelector("#apiModel");
    await p.keyboard.press("Escape");
    await p.waitForSelector("#modal", { state: "hidden" });
    assert(await p.isChecked("#welcome input[value=tune]"));
    await p.click("#skipModel");
    await p.waitForSelector("#welcome", {state: "detached"});
    await p.reload();
    await p.waitForFunction(() => typeof modeId !== "undefined" && modeId === "tune");
    await p.click(".topbar [data-act=settings]");
    await p.click("[data-page=general]");
    await p.click("#showWelcome");
    await p.setViewportSize({width: 760, height: 520});
    await pick("pro");
    await p.click("#addModel");
    await p.fill("#apiBase", "http://127.0.0.1:8080/v1");
    await p.fill("#apiModel", "welcome-test");
    await p.click("[data-act=apply]");
    await p.waitForSelector("#welcome", {state: "detached"});
    await p.reload();
    await p.waitForFunction(() => modeId === "pro" && selected);
    assert.equal(await p.locator("#welcome").count(), 0);
    assert.deepEqual(errors, []);
  } catch (e) {
    await diag.dump();
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
