const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const diag = require("./ui_diagnostics.cjs");

(async () => {
  const browser = await chromium.launch({
    channel: "chrome",
    headless: true,
    args: ["--disable-background-networking", "--disable-extensions"],
  });
  const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
  diag.watch(p);
  const errors = [],
    trials = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("request", (r) => {
    if (r.url().endsWith("/api/start")) errors.push("write");
    if (r.url().endsWith("/api/check_io")) trials.push(r.postDataJSON());
  });
  const click = (a) => p.locator(`[data-act=${a}]`).first().click();
  p.setDefaultTimeout(8000);
  try {
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector(".start-sheet", { timeout: 30000 });
    await click("settings");
    await p.selectOption("#models", "deepseek");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    await p.fill(
      "#words",
      "板上两个按钮和一个指示灯。一个按钮开始，另一个停止。已有控制板读取按钮并控制灯。",
    );
    await p.press("#words", "Enter");
    await p.waitForSelector(".io-view");
    await p.fill("#words", "保留未发送的补充");
    await click("checkIO");
    const state = (s) =>
      p.waitForSelector(`.io-view .port-result[data-state=${s}]`);
    await state("pending");
    assert.equal(await p.inputValue("#words"), "保留未发送的补充");
    for (const width of [320, 390, 760, 1024, 1440]) {
      await p.setViewportSize({ width, height: 940 });
      await p.click("#canvas [data-act=peerDialog]");
      assert.equal(await p.inputValue("#peerMv"), "");
      assert.equal(await p.locator(".peer-net").first().inputValue(), "");
      for (const id of ["#modal", ".io-view"]) {
        assert.ok(
          await p
            .locator(id)
            .evaluate((e) => e.scrollWidth <= e.clientWidth + 1),
          id + width,
        );
      }
      if (width !== 1440) await p.keyboard.press("Escape");
    }
    assert.equal(trials.length, 1);
    const submit = "#peerForm [type=submit]";
    await p.click(submit);
    await state("blocked");
    assert.equal(await p.locator("[data-act=prepareSheet]").count(), 0);
    await click("peerDialog");
    const pin = async (i, net, role) => {
      await p.locator(".peer-net").nth(i).selectOption(net);
      await p.locator(".peer-role").nth(i).selectOption(role);
    };
    await p.selectOption("#peerMv", "3300");
    await pin(0, "VIO", "supply");
    await pin(1, "GND", "ground");
    await pin(2, "KEY2", "in_low");
    await pin(3, "KEY1", "in_low");
    await pin(4, "LED1", "out_high");
    await p.click(submit);
    await state("crossed");
    assert.match(await p.innerText(".io-view"), /KEY1 3 → 4/);
    await click("peerDialog");
    await pin(2, "KEY1", "in_low");
    await pin(3, "KEY2", "in_low");
    await p.click(submit);
    await state("matched");
    await click("prepareSheet");
    const roles = p.locator("#ioLabels select");
    assert.equal(await roles.first().inputValue(), "");
    await roles.first().selectOption("停止");
    await roles.last().selectOption("停止");
    await p.click("#ioLabels button[type=submit]");
    assert.match(await p.innerText("#ioLabels [role=alert]"), /不同/);
    await roles.last().selectOption("开始");
    await p.click("#ioLabels button[type=submit]");
    await p.waitForSelector("#drawSheet");
    assert.match(await p.innerText("#modal"), /KEY1 · J1.3 → 停止/);
    await p.keyboard.press("Escape");
    await click("saveBrief");
    await p.waitForSelector(".history");
    await p.waitForSelector("#log[aria-busy=false]");
    await p.reload();
    await state("matched");
    await click("peerDialog");
    await p.selectOption("#peerMv", "5000");
    await p.click(submit);
    await state("blocked");
    assert.equal(trials.length, 5);
    assert.deepEqual(errors, []);
    console.log(
      "IO: draft, 5 widths, blank peer, crossing, matching, save, replay, voltage mismatch passed",
    );
  } catch (e) {
    await diag.dump();
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
