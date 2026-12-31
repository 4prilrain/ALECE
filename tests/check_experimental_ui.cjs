const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const p = await browser.newPage({ viewport: { width: 1366, height: 850 } });
    const errors = [], requests = [];
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("request", (r) => {
      const route = new URL(r.url()).pathname;
      if (route.startsWith("/api/")) requests.push(route);
    });
    p.setDefaultTimeout(8000);
    const pane = (id) => p.click(`[data-page=${id}]`);
    const open = async () => {
      await p.click(".topbar [data-act=settings]");
      await pane("experimental");
    };
    const apply = async () => {
      await p.click("#modal [data-act=apply]");
      await p.waitForSelector("#modal[open]", { state: "hidden" });
    };
    const toggle = (id) => p.click(`[data-output=${id}]`);
    const check = async (bits, disabled) => {
      const rows = await p.locator("#pane-experimental [role=switch]").evaluateAll(
        nodes => nodes.map(n => [Number(n.checked), Number(n.disabled)]));
      assert.equal(rows.map(r => r[0]).join(""), bits);
      assert.equal(rows.map(r => r[1]).join(""), disabled);
    };
    const shot = async name => {
      for (const selector of ["#modal", ".pref-nav", "#pane-experimental"]) {
        assert.ok(await p.locator(selector).evaluate(el => el.scrollWidth <= el.clientWidth + 1), name + selector);
      }
      if (process.env.MODE_SCREEN) await p.screenshot({
        path: path.join(process.env.MODE_SCREEN, name + ".png"),
      });
    };
    const startup = [];
    p.on("request", r => {
      if (["script", "stylesheet"].includes(r.resourceType())) startup.push(new URL(r.url()).pathname);
    });
    const response = await p.goto(process.env.DESK_PAGE);
    assert.equal(response.status(), 200);
    const policy = await response.headerValue("content-security-policy");
    assert.match(policy, /script-src 'sha256-[^']+';/);
    assert.match(policy, /style-src 'sha256-[^']+' 'sha256-[^']+';/);
    assert.doesNotMatch(policy, /unsafe-inline|unsafe-eval/);
    await p.check("#welcome input[value=standard]");
    await p.click("#skipModel");
    await p.waitForSelector(".start-sheet");
    assert.deepEqual(startup, []);
    assert.equal(await p.locator("script[src], link[rel=stylesheet]").count(), 0);
    await p.fill("#words", "保留输入");
    await open();
    assert.equal(await p.innerText("[data-page=experimental]"), "实验性功能");
    await check("0000", "0101");
    await shot("standard");
    await toggle("case");
    await check("1000", "0001");
    await toggle("case_check");
    await toggle("firmware");
    await toggle("compile");
    await check("1111", "0000");
    await shot("enabled");
    await toggle("case");
    await check("0011", "0100");
    await pane("tools");
    assert.equal(await p.locator("#path-platformio").count(), 1);
    assert.equal(await p.locator("#pane-tools [data-output]").count(), 0);
    assert.equal(await p.locator("#pane-modes [data-output]").count(), 0);
    if (process.env.ALECE_PLATFORMIO) {
      await p.fill("#path-platformio", process.env.ALECE_PLATFORMIO);
      await p.click('[data-tool="platformio"][data-method="check"]');
      await p.waitForSelector("#state-platformio.ready");
    }
    await pane("experimental");
    assert.match(await p.innerText("#help-compile"), /PlatformIO/);
    if (process.env.ALECE_PLATFORMIO)
      assert.ok(!(await p.innerText("#help-compile")).includes("未找到"));
    await check("0011", "0100");
    await apply();
    assert.equal(await p.inputValue("#words"), "保留输入");
    await p.reload();
    await open();
    await check("0011", "0100");
    await toggle("firmware");
    await check("0000", "0101");
    await p.click(".pref-foot [data-act=close]");
    await open();
    await check("0011", "0100");
    await pane("modes");
    await p.click("[data-pref=new]");
    await p.fill("#modeName", "独立设置");
    await pane("experimental");
    await check("0011", "0100");
    await toggle("case");
    await toggle("case_check");
    await pane("modes");
    await p.uncheck("[data-allow=step]");
    await pane("experimental");
    await check("1011", "0100");
    await p.selectOption("#outputMode", "teach");
    await check("1010", "0100");
    await p.selectOption("#outputMode", "standard");
    await check("0011", "0100");
    await p.click("#resetOutputs");
    await check("0000", "0101");
    await pane("general");
    await p.selectOption("#general-language", "en");
    await apply();
    await open();
    assert.equal(await p.innerText("[data-page=experimental]"), "Experimental features");
    await check("0000", "0101");
    await shot("english");
    for (const width of [390, 320]) {
      await p.setViewportSize({ width, height: 750 });
      await shot("narrow-" + width);
    }
    await toggle("firmware");
    await toggle("compile");
    await pane("modes");
    await p.click("[data-pref=reset]");
    await pane("experimental");
    await check("0000", "0101");
    await apply();
    assert.deepEqual(errors, []);
    assert.ok(!requests.some(r => /preview|plan_design|start|probe/.test(r)));
    console.log("PASS", "default, dependencies, persistence, cancel, custom mode, permissions, reset, English, 390px, 320px");
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
