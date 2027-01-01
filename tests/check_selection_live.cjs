const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { writeFileSync } = require("node:fs");
const path = require("node:path");
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const usage = [], errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(10000);
  const open = async () => {
    await page.click(".topbar [data-act=settings]");
    await page.click("[data-page=controllers]");
    await page.selectOption("#partCategory", "sensors");
    await page.click(".selection-panel > summary");
    await page.fill("#partNeed", "3.3V 主板用 I2C 本地温度传感器，要求 TMP102AIDRLR。");
  };
  const search = async button => {
    const wait = page.waitForResponse(r => r.url().endsWith("/api/select_parts"), { timeout: 125000 });
    await page.click(button);
    const result = await (await wait).json();
    assert.ok(result.items, result.error);
    usage.push({ reused: result.reused, calls: result.calls });
    writeFileSync(path.join(process.env.SELECTION_ROOT, "usage.json"), JSON.stringify(usage));
    await page.waitForSelector("#partFindings article");
    assert.match(await page.innerText("#partFindings"), /TMP102AIDRLR/);
  };
  try {
    await page.goto(process.env.DESK_PAGE);
    await open();
    await search("#partExpand");
    assert.deepEqual(usage[0].calls.map(c => c.stage), ["part_selection", "part_review"]);
    assert.ok(usage[0].calls.every(c => c.provider === "deepseek" && c.status === "ok"));
    await page.screenshot({ path: path.join(process.env.SELECTION_ROOT, "selection.png") });
    await page.click("#partFindings article:has-text('TMP102AIDRLR') [data-adopt]");
    await page.click("#modal [data-act=apply]");
    await page.waitForSelector("#modal[open]", { state: "hidden" });
    await page.reload();
    await page.setViewportSize({ width: 640, height: 840 });
    await open();
    await search("#partSelect");
    assert.deepEqual(usage[1], { reused: true, calls: [] });
    assert.equal(await page.locator("[data-adopt]").count(), 0);
    assert.equal(await page.locator("[data-refresh]").count(), 1);
    assert.equal(await page.locator("#pane-controllers").evaluate(e => e.scrollWidth <= e.clientWidth + 1), true);
    await page.screenshot({ path: path.join(process.env.SELECTION_ROOT, "reuse.png") });
    await page.click("#mcuReset");
    assert.doesNotMatch(await page.innerText("#mcuList"), /TMP102AIDRLR/);
    await page.keyboard.press("Escape");
    await open();
    assert.match(await page.innerText("#mcuList"), /TMP102AIDRLR/);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e.message.replace(/http\S+/g, "[local]")); process.exitCode = 1; });
