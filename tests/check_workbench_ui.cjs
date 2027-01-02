const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const diag = require("./ui_diagnostics.cjs");
(async () => {
  const browser = await chromium.launch({
    channel: "chrome",
    headless: true,
    args: ["--disable-background-networking", "--disable-extensions"],
  });
  try {
    const p = await browser.newPage();
    diag.watch(p);
    let failures = [];
    let writes = 0,
      previews = 0;
    p.on("request", (r) => {
      if (r.url().endsWith("/api/start")) writes++;
      if (r.url().endsWith("/api/preview")) previews++;
    });
    p.setDefaultTimeout(7000);
    p.on("pageerror", (e) => failures.push(e.message));
    p.on("console", (m) => {
      if (m.type() === "error") failures.push(m.text().slice(0, 110));
    });
    const click = async (act, value) =>
      p
        .locator(
          `[data-act="${act}"]${value ? '[data-value="' + value + '"]' : ""}`,
        )
        .first()
        .click();
    const show = async (name, w, h) => {
      await p.setViewportSize({ width: w, height: h });
      await p.evaluate(() => document.fonts.ready);
      await p.waitForTimeout(150);
      const overflow = await p.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      );
      if (overflow) failures.push([name, w, "overflow", overflow]);
      const fits = await p.locator(".topbar").evaluate((bar) => {
        const logo = bar.querySelector(".brand").getBoundingClientRect();
        return (
          logo.width >= 90 &&
          logo.height <= bar.clientHeight &&
          bar.scrollWidth <= bar.clientWidth
        );
      });
      assert.ok(fits, `Header must fit at ${w}px`);
    };
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector(".start-sheet", { timeout: 30000 });
    const checkBrand = async (selector, file) => {
      const actual = await p.locator(selector).evaluate(async (img) => {
        await img.decode();
        return (await fetch(img.src)).text();
      });
      const artwork = path.join(__dirname, "../docs/brand", file);
      assert.equal(
        actual.replaceAll("\r\n", "\n"),
        fs.readFileSync(artwork, "utf8").replaceAll("\r\n", "\n"),
        "Use the standalone symbol followed by all five letters of ALECE",
      );
    };
    await checkBrand(".topbar .brand", "horizontal-on-dark.svg");
    assert.equal(await p.locator(".part").count(), 0);
    const ask = async (t) => {
      await p.locator("#words").fill(t);
      await click("preview");
    };
    await show("first-use", 1440, 960);
    assert.match(await p.innerText(".agent-head"), /未选模型/);
    const shot = async (name) => {
      if (process.env.MODE_SCREEN)
        await p.screenshot({
          path: path.join(process.env.MODE_SCREEN, name + "-1631.png"),
        });
    };
    await shot("first-use");
    await ask("先低通再分压");
    await p.waitForSelector(".model-empty");
    await checkBrand(".pref-brand", "horizontal.svg");
    await shot("add-first");
    assert.equal(
      await p.locator("#models, #modelList [data-act=probe]").count(),
      0,
    );
    assert.ok(await p.isDisabled("#remember"));
    await click("editModel");
    assert.ok(await p.isEnabled("#remember"));
    await click("backModels");
    await p.keyboard.press("Escape");
    assert.equal(await p.inputValue("#words"), "先低通再分压");
    assert.equal(previews, 0);
    await click("preview");
    await click("editModel");
    await p.fill("#apiBase", "http://127.0.0.1:18080/v1");
    await p.fill("#apiModel", "test-instruct");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    assert.match(await p.innerText(".agent-head"), /test-instruct/);
    assert.equal(previews, 0);
    for (const [t, label] of [
      ["三键控制台，从左到右是复制、粘贴、撤销", "按键输入板"],
      ["做一块先分压再低通的信号调理板", "无源信号链"],
      ["两口 I²C 扩展板，接显示屏和光照传感器", "I²C 扩展板"],
    ]) {
      await ask(t);
      await p.waitForSelector("#start");
      assert.ok(await p.isDisabled("#start"));
      assert.ok((await p.innerText("#plan")).includes(label));
      assert.equal(await p.locator("#serial,#light").count(), 0);
      await click("new");
    }
    await ask("我想做一个便携蓝牙音箱");
    await p.waitForSelector("#idea");
    assert.equal(await p.locator("#start").count(), 0);
    assert.match(await p.innerText("#idea"), /无线通信/);
    await click("refine");
    assert.match(await p.innerText("#idea h2"), /蓝牙音箱/);
    assert.equal(await p.inputValue("#words"), "");
    await click("new");
    await p.click("#workMode");
    await click("chooseMode", "tune");
    await p.waitForSelector("#workMode[data-mode=tune]:enabled");
    assert.match(await p.innerText(".start-sheet"), /最近的本地版本/);
    const beforeOpen = previews;
    await p.click('.start-sheet [data-act=open][data-value="station-20261214-120000-11111111"]');
    await p.waitForSelector(".part");
    await click("tuneExample");
    assert.equal(await p.inputValue("#words"), "增加调试串口");
    assert.equal(previews, beforeOpen);
    await p.fill("#words", "");
    await shot("tune-station");
    await show("desk141", 1366, 768);
    await shot("board");
    await show("desk141", 320, 720);
    await show("desk141", 390, 844);
    await shot("board-narrow");
    await show("desk141", 1024, 768);
    await show("desk141", 1536, 864);
    await show("desk141", 760, 720);
    await p.setViewportSize({ width: 1366, height: 768 });
    assert.equal(await p.locator(".part").count(), 22);
    const selectPart = async (ref) =>
      p
        .locator("[data-ref=" + ref + "] .package")
        .first()
        .click();
    await selectPart("U1");
    await p.waitForSelector("#part-info:not([hidden])");
    assert.match(await p.innerText("#part-info"), /STM32/);
    await click("explain");
    await p.waitForSelector(".lookup");
    assert.match(await p.innerText(".lookup"), /STM32F103C8T6/);
    await show("part141", 1366, 768);
    await show("part141", 390, 844);
    await p.setViewportSize({ width: 1366, height: 768 });
    await click("tab", "bom");
    await p.waitForSelector("tr.target");
    await click("part", "C2");
    await p.waitForSelector("[data-ref=C2].selected");
    await click("unpick");
    await click("tab", "schematic");
    await p.locator("#drawing").evaluate((img) => img.decode());
    await click("zoom", "1.25");
    assert.equal(await p.innerText("#zoom-label"), "125%");
    assert.equal(await p.locator('#presets [data-act="fill"]').count(), 0);
    await ask("再加光照");
    await p.waitForSelector("#start");
    assert.ok(await p.isDisabled("#start"));
    await show("plan", 1366, 768);
    await show("plan141", 390, 844);
    await p.setViewportSize({ width: 1366, height: 768 });
    assert.equal(await p.innerText("#zoom-label"), "125%");
    await click("tab", "map");
    await show("module-only", 1366, 768);
    assert.equal(await p.locator("[data-mark]").count(), 1);
    assert.equal(await p.locator("[data-mark=J3]").count(), 1);
    assert.match(await p.innerText(".impact"), /BH1750/);
    assert.equal(await p.locator("[data-mark=J4]").count(), 0);
    await p.locator("#serial").check();
    assert.equal(await p.locator("#diff-marks").count(), 0);
    const priorPreviews = previews;
    await click("replan");
    await p.waitForSelector('#start[data-act="start"]');
    assert.equal(previews, priorPreviews);
    assert.equal(await p.inputValue("#words"), "");
    assert.equal(await p.isChecked("#serial"), true);
    assert.equal(await p.isChecked("#light"), true);
    assert.equal(await p.locator("[data-mark]").count(), 3);
    assert.equal(await p.locator(".ghost[data-mark=J4]").count(), 1);
    assert.equal(await p.locator("[data-ref=J4]").count(), 0);
    await click("marks");
    assert.equal(await p.locator("#diff-marks").count(), 0);
    await click("marks");
    await click("tab", "schematic");
    await click("locateChanges");
    assert.equal(await p.locator(".new-signals").count(), 1);
    await p.locator("#words").fill("不要光照");
    assert.equal(await p.locator("#diff-marks").count(), 0);
    assert.equal(await p.locator("#start").count(), 0);
    await click("new");
    await p.click("#workMode");
    await click("chooseMode", "standard");
    await p.waitForSelector("#workMode[data-mode=standard]:enabled");
    await ask("做一个可以随身带着的无线音箱");
    await p.waitForSelector("#idea");
    assert.equal(await p.locator("#start").count(), 0);
    await click("new");
    await ask("三键控制台，从左到右是复制、粘贴、撤销");
    await p.waitForSelector("#start");
    await show("new141", 1366, 768);
    for (const ch of "按这个做") await p.locator("#words").pressSequentially(ch);
    assert.equal(await p.locator("#start").count(), 0);
    await p.press("#words", "Enter");
    await p.waitForSelector("#start");
    assert.match(await p.innerText("#log"), /方案已就绪/);
    await click("edit");
    await p.locator("#words").fill("想看桌面温湿度，还想把数据传到电脑");
    await p.locator("#words").press("Enter");
    await p.waitForSelector("[data-act=answer]");
    await click("answer", "yes");
    await p.waitForSelector("#serial:checked");
    await p.locator("#words").fill("加上蓝牙");
    assert.equal(await p.locator("#start").count(), 0);
    await click("preview");
    await p.waitForSelector("#idea");
    assert.equal(await p.locator("#start").count(), 0);
    await click("open", "station-20261214-130000-22222222");
    await p.waitForSelector("[data-ref=J4]");
    await show("saved", 1366, 768);
    assert.match(await p.innerText(".impact[data-mode=saved]"), /与方案一致/);
    assert.equal(await p.locator(".real[data-mark=J4]").count(), 1);
    await click("origin");
    await p.waitForFunction(
      () => document.querySelectorAll(".part").length === 22,
    );
    assert.equal(await p.locator("#diff-marks").count(), 0);
    await click("open", "station-20261214-130000-22222222");
    await p.waitForSelector("[data-ref=J4]");
    await p.reload();
    await p.waitForSelector("[data-ref=J4]");
    await click("tab", "checks");
    await show("checks141", 1366, 768);
    assert.match(await p.innerText(".agent-head"), /未选模型/);
    const beforeLookups = previews;
    await p.locator("#words").fill("/定位 U1");
    await click("preview");
    await p.waitForSelector("[data-ref=U1].selected");
    await p.locator("#words").fill("J4 是什么？");
    await click("preview");
    await p.waitForSelector("[data-ref=J4].selected");
    assert.match(await p.innerText("#log"), /调试串口/);
    assert.equal(previews, beforeLookups);
    await click("settings");
    await p.waitForSelector("dialog[open]");
    await click("apply");
    await click("expand");
    await p.keyboard.press("Escape");
    await click("tab", "layout");
    await p.locator("#drawing").evaluate((img) => img.decode());
    assert.deepEqual(failures, []);
    assert.equal(writes, 0);
    console.log(
      "UI: placement, lookup, revisions, clarification, no-EDA preview, reload, branding and six board widths passed",
    );
  } catch (e) {
    await diag.dump();
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(String(e).slice(0, 700));
  process.exitCode = 1;
});
