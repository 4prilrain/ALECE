const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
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
    if (r.url().endsWith("/api/find_parts")) trials.push(r.postDataJSON());
  });
  const click = (a) => p.locator(`[data-act=${a}]`).first().click();
  const shot = async (id) => {
    if (process.env.MEASURE_SCREEN) {
      await p.evaluate(() => document.fonts.ready);
      await p.mouse.move(1, 1);
      await p.screenshot({
        path: path.join(process.env.MEASURE_SCREEN, id + ".png"),
      });
    }
  };
  p.setDefaultTimeout(8000);
  try {
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector(".start-sheet", { timeout: 30000 });
    await click("settings");
    await p.selectOption("#models", "deepseek");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    await p.fill("#words", "我想在书架旁记录周围的变化。");
    await p.press("#words", "Enter");
    await p.waitForSelector("[data-act=guide]");
    assert.equal(await p.locator("[data-act=measureDialog]").count(), 0);
    await click("guide");
    await p.click('#guideFields [data-pick="1"]');
    await p.click("#guideSubmit");
    await p.waitForSelector(".measure-view");
    assert.match(await p.innerText(".measure-view"), /温度 \+ 环境光/);
    await p.fill("#words", "保留这条未发的补充");
    await click("measureDialog");
    const submit = "#measureForm [type=submit]";
    assert.equal(await p.locator("#measureForm input:checked").count(), 0);
    assert.ok(await p.isDisabled(submit));
    assert.match(await p.innerText("#measureForm"), /20 件/);
    assert.match(await p.innerText("#measureForm"), /9 件/);
    await p.keyboard.press("Escape");
    assert.equal(trials.length, 0);
    for (const width of [320, 390, 760, 1024, 1440]) {
      await p.setViewportSize({ width, height: 940 });
      await p.click("#canvas [data-act=measureDialog]");
      await p.check("#measureForm input[value=onboard]");
      for (const id of ["#modal", ".measure-view"])
        assert.ok(
          await p
            .locator(id)
            .evaluate((e) => e.scrollWidth <= e.clientWidth + 1),
          id + width,
        );
      if (width !== 1440) await p.keyboard.press("Escape");
    }
    await shot("compare-164");
    await p.click(submit);
    await p.waitForSelector(".wiring-sheet[data-state=review]");
    assert.equal(await p.inputValue("#words"), "保留这条未发的补充");
    assert.match(await p.innerText(".measure-view"), /板内连接/);
    assert.doesNotMatch(
      await p.innerText(".parts-sheet:not(.wiring-sheet)"),
      /未确认，不能接线|已移除的模型/,
    );
    assert.equal(await p.locator(".wiring-sheet article").count(), 3);
    assert.equal(await p.locator("[data-act=wireDialog]").count(), 0);
    await shot("measured-164");
    await p.click("#workMode");
    await p.click("#modeList [data-value=pro]");
    await p.waitForSelector("#workMode[data-mode=pro]:enabled");
    await click("wireDialog");
    for (const selector of [
      "#wireController",
      ".wire-host",
      ".wire-io",
      ".wire-choice",
    ]) {
      assert.ok(await p.locator(selector).first().isDisabled());
    }
    assert.ok(await p.isHidden("#wireAdd"));
    assert.equal(await p.locator("#wireSlots button:visible").count(), 0);
    assert.equal(await p.locator(".wire-address option").count(), 10);
    await p.locator(".wire-address").first().selectOption({ label: "0x49" });
    await p.click('#wireForm [type="submit"]');
    await p.waitForSelector("#log[aria-busy=false]");
    assert.match(await p.innerText(".wiring-sheet"), /0x49/);
    await click("saveBrief");
    await p.waitForSelector(".history");
    await p.waitForSelector("#log[aria-busy=false]");
    await p.reload();
    await p.waitForSelector(".wiring-sheet");
    assert.equal(trials.length, 1);
    assert.match(await p.innerText(".wiring-sheet"), /0x49/);
    const choose = async () => {
      await click("measureDialog");
      await p.check("#measureForm input[value=external]");
      await p.click(submit);
      await p.waitForSelector("#log[aria-busy=false]");
    };
    await choose();
    assert.match(await p.innerText(".measure-view"), /供电、地、数据、时钟/);
    assert.match(await p.innerText(".measure-view"), /不能按位置直接插接/);
    assert.equal(await p.locator(".wiring-sheet article").count(), 2);
    await click("prepareSheet");
    await p.waitForSelector("#drawSheet");
    assert.match(await p.innerText("#modal"), /VIO \/ GND \/ SDA \/ SCL/);
    await p.keyboard.press("Escape");
    await choose();
    assert.match(await p.innerText(".measure-view"), /未通过核对/);
    assert.equal(
      await p.locator(".wiring-sheet,[data-act=prepareSheet]").count(),
      0,
    );
    assert.equal(trials.length, 3);
    for (const x of trials)
      assert.deepEqual(Object.keys(x).sort(), ["path", "source"]);
    assert.deepEqual(errors, []);
    console.log(
      "Measurements: explicit choice, 5 widths, cancel, both routes, pro address edit, save/reopen, header order, incomplete evidence, no CAD passed",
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
