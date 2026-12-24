const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const diag = require("./ui_diagnostics.cjs");
(async () => {
  const browser = await chromium.launch({
    channel: "chrome",
    headless: true,
    args: ["--disable-background-networking", "--disable-extensions"],
  });
  try {
    const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
    diag.watch(p);
    p.setDefaultTimeout(12000);
    const errors = [];
    let designs = 0;
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("request", (r) => {
      if (r.url().endsWith("/api/start")) errors.push("write");
      if (r.url().endsWith("/api/plan_design")) designs++;
    });
    const click = async (a) => p.locator(`[data-act=${a}]`).first().click();
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector(".start-sheet", { timeout: 30000 });
    await click("settings");
    await p.selectOption("#models", "deepseek");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    await p.fill("#words", "八通道高速数据采集卡，每路 1 MS/s，16 位");
    await p.press("#words", "Enter");
    await p.waitForSelector(".system-flow");
    await click("partDialog");
    await p.selectOption("#partBlock", "2");
    await p.click("[data-act=lookupParts][data-value=model]");
    await p.waitForSelector(".parts-sheet");
    const before = await p.innerText(".parts-sheet");
    assert.match(before, /0S0，手册 OS0/);
    assert.match(before, /转换 · 模型提议/);
    await click("saveBrief");
    await p.waitForSelector(".history");
    await p.waitForSelector("#log[aria-busy=false]");
    await p.reload();
    await p.waitForSelector(".parts-sheet");
    assert.equal(await p.innerText(".parts-sheet"), before);
    await click("wireDialog");
    await p.fill(".wire-host", "1.8");
    await p.click("#wireForm button[type=submit]");
    await p.waitForSelector(".wiring-sheet[data-state=blocked]");
    assert.match(await p.innerText(".wiring-sheet"), /电平不同/);
    await click("wireDialog");
    assert.equal(await p.inputValue(".wire-host"), "1.8");
    assert.equal(await p.locator("[data-act=prepareSheet]").count(), 0);
    await p.fill(".wire-host", "3.3");
    await p.click("#wireAdd");
    assert.equal(await p.locator("#wireSlots fieldset").count(), 2);
    await p.locator("#wireSlots fieldset button").last().click();
    await p.click("#wireForm button[type=submit]");
    await p.waitForSelector(".wiring-sheet[data-state=review]");
    await click("prepareSheet");
    await p.waitForSelector("#drawSheet");
    assert.equal(await p.locator(".sheet-ports li").count(), 6);
    await p.keyboard.press("Escape");
    const solution = await p.innerText(".wiring-sheet");
    assert.match(solution, /22 根主控信号线/);
    await click("saveBrief");
    await p.waitForSelector("#log[aria-busy=false]");
    await p.reload();
    await p.waitForSelector(".wiring-sheet");
    assert.equal(await p.innerText(".wiring-sheet"), solution);
    await p.locator(".wiring-sheet article summary").click();
    assert.equal(await p.locator(".wiring-sheet article tbody tr").count(), 64);
    for (const width of [1440, 1024, 760, 390]) {
      await p.setViewportSize({ width, height: 880 });
      assert.equal(
        await p
          .locator(".wiring-sheet")
          .evaluate((el) => el.scrollWidth - el.clientWidth),
        0,
      );
      await click("wireDialog");
      assert.equal(
        await p
          .locator("#modal")
          .evaluate((el) => el.scrollWidth - el.clientWidth),
        0,
      );
      await p.keyboard.press("Escape");
    }
    await p.setViewportSize({ width: 1440, height: 940 });
    await click("partDialog");
    assert.equal(
      await p.locator("[data-act=lookupParts][data-value=model]").count(),
      0,
    );
    await p.click("[data-act=lookupParts][data-value=manual]");
    assert.match(await p.innerText("#partMessage"), /请先输入/);
    await p.fill("#partQuery", "AD7606C-16BSTZ");
    await p.click("[data-act=lookupParts][data-value=manual]");
    await p.waitForSelector('.parts-sheet article small:has-text("手动指定")');
    assert.equal(await p.locator(".wiring-sheet").count(), 0);
    await p.click(".part-pins >> xpath=../summary");
    assert.equal(await p.locator(".part-pins span").count(), 64);
    assert.equal(await p.locator("#start").count(), 0);
    for (const width of [1440, 1024, 760, 390]) {
      await p.setViewportSize({ width, height: 880 });
      assert.equal(
        await p.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        0,
      );
    }
    await p.setViewportSize({ width: 1440, height: 940 });
    await click("detach");
    await click("settings");
    await p.selectOption("#models", "deepseek");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    await p.fill("#words", "振动记录，每路 4 kS/s，另测功耗");
    await p.press("#words", "Enter");
    await p.waitForSelector(".system-flow");
    await click("partDialog");
    await p.locator(".part-form details summary").click();
    await p.fill("#partQuery", "ADS131M08IPBS INA226AIDGSR STM32F103C8T6");
    await p.click("[data-act=lookupParts][data-value=manual]");
    await p.waitForSelector(".host-hint");
    await p.click("[data-act=wireDialog][data-value=combined]");
    assert.equal(await p.inputValue("#wireController"), "2");
    assert.equal(await p.locator("#wireSlots fieldset").count(), 2);
    assert.equal(await p.inputValue("#wireRate"), "4000");
    await p.selectOption("#wireSpiKhz", "500");
    const applyWiring = async (state) => {
      const response = p.waitForResponse((r) =>
        r.url().endsWith("/api/plan_wiring"),
      );
      await p.click("#wireForm button[type=submit]");
      const data = await (await response).json();
      assert.equal(
        data.wiring?.state,
        state,
        data.error || data.wiring?.errors.join(" "),
      );
      await p.waitForSelector(".wiring-sheet[data-state=" + state + "]");
      await p.waitForSelector("#log[aria-busy=false]");
      return data.wiring;
    };
    const blocked = await applyWiring("blocked");
    assert.match(blocked.errors.join(" "), /CLKIN/);
    assert.match(blocked.errors.join(" "), /960,000/);
    assert.equal(await p.locator("[data-act=prepareSheet]").count(), 0);
    await click("wireDialog");
    await p.selectOption("#wireClock", "8192000");
    await p.selectOption("#wireSpiKhz", "2000");
    await p.click("#hostOptions summary");
    await p.fill("#wireReserve", "PB6 PA5");
    const good = await applyWiring("review");
    assert.equal(good.interfaces.connected, 8);
    assert.match(await p.innerText(".module-links"), /48%/);
    await click("saveBrief");
    await p.waitForSelector("#log[aria-busy=false]");
    await p.reload();
    await p.waitForSelector(".module-links");
    assert.match(await p.innerText(".module-links"), /SPI2/);
    assert.match(await p.innerText(".module-links"), /I2C2/);
    await p.click(".module-links summary");
    assert.equal(await p.locator(".module-links tbody tr").count(), 8);
    for (const width of [1440, 1024, 760, 390]) {
      await p.setViewportSize({ width, height: 900 });
      assert.equal(
        await p
          .locator(".wiring-sheet")
          .evaluate((el) => el.scrollWidth - el.clientWidth),
        0,
      );
      await click("wireDialog");
      assert.equal(
        await p
          .locator("#modal")
          .evaluate((el) => el.scrollWidth - el.clientWidth),
        0,
      );
      await p.keyboard.press("Escape");
    }
    await p.setViewportSize({ width: 1440, height: 940 });
    await click("prepareSheet");
    await p.waitForSelector("#drawSheet");
    assert.match(await p.innerText("#modal"), /板载 U3/);
    assert.equal(await p.locator(".sheet-ports li").count(), 6);
    await p.keyboard.press("Escape");
    await click("wireDialog");
    await p.selectOption("#wireController", "external");
    const ext = await applyWiring("review");
    assert.deepEqual(ext.interfaces.pending, []);
    assert.equal(ext.interfaces.connected, 0);
    assert.equal(await p.locator(".module-links table").count(), 0);
    await click("detach");
    await click("settings");
    await p.selectOption("#models", "deepseek");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    await p.click(`[data-act=open][data-value="${process.env.INPUT_DRAFT}"]`);
    await p.waitForSelector("#log[aria-busy=false]");
    await click("designOutline");
    await p.waitForSelector(".design-recovery");
    assert.equal(designs, 1);
    assert.equal(await p.locator('[data-act=designOutline]').count(), 0);
    assert.doesNotMatch(await p.innerText("#next"), /重复推荐|重试|再试/);
    assert.equal(await p.inputValue("#words"), "");
    await click("inputStudy");
    await p.waitForSelector("#buildStudy");
    assert.match(await p.innerText("#modal"), /12 个零件/);
    assert.match(await p.innerText("#modal"), /不含电池、充电和固件/);
    await p.keyboard.press("Escape");
    assert.deepEqual(errors, []);
    console.log(
      "Parts UI: focused suggestion, manual lookup, pin comparison, blocked + corrected wiring, save, reload, controller pairing, SPI rate, pin reservations, external mode, invalidation, input recovery, no CAD and four widths passed",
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
