const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
const diag = require("./ui_diagnostics.cjs");
(async () => {
  const { GOAL, DETAIL, DESK_PAGE, LIVE_DIR } = process.env;
  const browser = await chromium.launch({
    channel: "chrome",
    headless: true,
    args: ["--disable-background-networking", "--disable-extensions"],
  });
  const page = await browser.newPage({
    viewport: { width: 1440, height: 980 },
  });
  diag.watch(page);
  const errors = [],
    posts = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (r) => {
    if (r.method() === "POST") posts.push(new URL(r.url()).pathname);
  });
  page.setDefaultTimeout(LIVE_DIR ? 95000 : 6000);
  const enter = async (text) => {
    await page.fill("#words", text);
    await page.press("#words", "Enter");
  };
  const click = (a) => page.locator(`[data-act=${a}]`).first().click();
  const count = (op) => posts.filter((x) => x === "/api/" + op).length;
  const shot = async (name) => {
    if (LIVE_DIR)
      await page.screenshot({ path: path.join(LIVE_DIR, name + ".png") });
  };
  const settled = async () => {
    await page.waitForSelector('#log[aria-busy="false"]');
    assert.equal(await page.locator(".preview-error").count(), 0);
  };
  try {
    await page.goto(DESK_PAGE, { timeout: LIVE_DIR ? 95000 : 30000 });
    await page.waitForSelector(".start-sheet", {
      timeout: LIVE_DIR ? 95000 : 30000,
    });
    await enter(GOAL);
    await page.selectOption("#models", "deepseek");
    await click("apply");
    await page.waitForSelector("#modal[open]", { state: "hidden" });
    await page.press("#words", "Enter");
    await page.waitForSelector("#idea");
    await settled();
    assert.equal(await page.locator("[data-act=prepareInterface]").count(), 0);
    assert.doesNotMatch(await page.innerText("#log"), /不能自动画完整板/);
    assert.match(await page.innerText("#log"), /器件|PCB|调速/);
    await enter(DETAIL);
    await page.waitForSelector(".decided");
    await settled();
    assert.match(await page.innerText("#idea"), /480–1440 W[\s\S]*40–120 A/);
    assert.equal(await page.locator("[data-act=prepareInterface]").count(), 1);
    await shot("scope");
    await enter("开始吧");
    await page.waitForSelector("#buildInterface");
    assert.equal(count("preview"), 2);
    assert.equal(count("start"), 0);
    assert.match(await page.innerText("#modal"), /PWM4[\s\S]*DIR4/);
    assert.doesNotMatch(await page.innerText(".decided"), /开始吧/);
    await shot("confirm");
    for (const width of [390, 1024, 1440]) {
      await page.setViewportSize({ width, height: 850 });
      assert.ok(
        await page
          .locator("#modal")
          .evaluate((el) => el.scrollWidth <= el.clientWidth),
      );
    }
    await page.keyboard.press("Escape");
    await click("saveBrief");
    await page.waitForSelector(".history");
    await settled();
    await page.reload();
    await page.waitForSelector(".decided");
    await settled();
    await enter("按这个做");
    await page.waitForSelector("#buildInterface");
    assert.equal(count("prepare_interface"), 2);
    assert.equal(count("start"), 0);
    if (LIVE_DIR) {
      await page.click("#buildInterface");
      await page.waitForSelector("[data-act=resumeIdea]", { timeout: 210000 });
      await settled();
      assert.equal(count("start"), 1);
      assert.equal(await page.locator("#drawing .part").count(), 25);
      await shot("board");
      await click("resumeIdea");
      await page.waitForSelector(".decided");
      await settled();
      assert.equal(count("resume_idea"), 1);
      assert.equal(await page.innerText("#idea h2"), GOAL);
      assert.equal(await page.innerText(".decided li"), DETAIL);
    } else {
      // The provider rejects the first plan of an unrelated project. No
      // automatic retries or drawing; the rejected suggestion stays private.
      await page.keyboard.press("Escape");
      await click("new");
      const source = "给3组外部时钟信号和数据信号做一块3.3V缓冲子板";
      await page.waitForSelector(".start-sheet");
      await enter(source);
      // Reload did not implicitly persist the model selection.
      await page.selectOption("#models", "deepseek");
      await click("apply");
      await page.waitForSelector("#modal[open]", { state: "hidden" });
      await page.press("#words", "Enter");
      await page.waitForSelector("[data-act=recoverInterface]");
      assert.equal(await page.inputValue("#words"), source);
      assert.doesNotMatch(await page.innerText("#log"), /NEVER DISPLAY/);
      await page.fill("#words", source + "，改成5V");
      await click("recoverInterface");
      assert.equal(count("prepare_interface"), 2);
      await page.fill("#words", source);
      await click("recoverInterface");
      await page.waitForSelector("#buildInterface");
      assert.match(await page.innerText("#idea"), /没有采用模型/);
      assert.match(await page.innerText("#modal"), /CLK3[\s\S]*DATA3/);
      assert.equal(count("prepare_interface"), 3);
      assert.equal(count("start"), 0);
      await page.keyboard.press("Escape");
      await click("new");
      await page.waitForSelector(".start-sheet");
      const motor = "给我一块12V无刷电机驱动板，四路输出，单锂电池输入。";
      await enter(motor);
      await page.waitForSelector("#intake");
      await settled();
      assert.equal(count("preview"), 4);
      assert.equal(await page.inputValue("#words"), "");
      assert.match(await page.innerText("#intake"), /四路输出[\s\S]*单锂电池输入[\s\S]*一节电芯/);
      assert.doesNotMatch(await page.innerText("body"), /NEVER DISPLAY|预览未完成/);
      assert.equal(await page.locator("#start,[data-act=prepareInterface]").count(), 0);
      const download = page.waitForEvent("download");
      await click("downloadBrief");
      const file = await download;
      const brief = require("node:fs").readFileSync(await file.path(), "utf8");
      assert.ok(brief.includes(motor));
      assert.doesNotMatch(brief, /NEVER DISPLAY/);
      await click("pickDetail");
      assert.equal(await page.inputValue("#words"), "是一节电芯");
      assert.equal(count("preview"), 4);
      await page.press("#words", "Enter");
      await page.getByText("这些通道需要同时工作，还是可以轮流工作？", {exact: true}).waitFor();
      await settled();
      assert.equal(count("preview"), 5);
      await click("pickDetail");
      await page.press("#words", "Enter");
      await page.waitForSelector("#idea");
      await settled();
      assert.equal(await page.innerText("#idea h2"), motor);
      assert.match(await page.innerText(".decided"), /一节电芯[\s\S]*同时工作/);
      assert.doesNotMatch(await page.innerText("body"), /NEVER DISPLAY/);
      assert.equal(count("start"), 0);
      // User-provided multi-turn interaction: keep the lookup on both sides of save/reopen.
      const {MULTI_GOAL, MULTI_STEPS, COMMAND, ADC, CODE} = process.env;
      await click("new");
      await page.waitForSelector(".start-sheet");
      await enter(MULTI_GOAL);
      await page.waitForSelector("#idea");
      await settled();
      const steps = MULTI_STEPS.split("|");
      for (const [i, detail] of steps.entries()) {
        await enter(detail);
        await page.locator("#idea .decided li").nth(i).waitFor();
        await settled();
      }
      assert.equal(count("preview"), 12);
      await click("guide");
      assert.equal(await page.locator("#guideFields fieldset").count(), 1);
      assert.equal(await page.locator("#guideFields input").getAttribute("aria-label"), "反馈方式");
      await page.keyboard.press("Escape");
      await click("partDialog");
      if (!await page.locator("#partQuery").isVisible())
        await page.locator("#modal details:has(#partQuery) summary").click();
      await page.fill("#partQuery", ADC);
      await page.click("[data-act=lookupParts][data-value=manual]");
      await page.waitForSelector(".parts-sheet article");
      await settled();
      const downloadParts = page.waitForEvent("download");
      await click("downloadBrief");
      const exported = require("node:fs").readFileSync(await (await downloadParts).path(), "utf8");
      assert.ok(exported.includes(ADC) && exported.includes(CODE));
      for (const i of [1, 2]) {
        await enter(COMMAND);
        await page.waitForSelector("#buildInterface");
        assert.equal(count("preview"), 12);
        assert.equal(count("find_parts"), 1);
        assert.equal(count("prepare_interface"), 3 + i);
        assert.equal(count("start"), 0);
        assert.match(await page.innerText("#modal"), /PWM4[\s\S]*DIR4/);
        assert.deepEqual(await page.locator("#idea .decided li").allTextContents(), steps);
        assert.ok((await page.innerText(".parts-sheet")).includes(ADC));
        await page.keyboard.press("Escape");
        if (i === 1) {
          await click("saveBrief");
          await page.waitForSelector(".history");
          await settled();
          await page.reload();
          await page.waitForSelector(".parts-sheet article");
          await settled();
        }
      }
      console.log("Five supplements, one lookup; command before/after reopen: no extra planning, lookup or implicit start.");
      await click("new");
      await page.waitForSelector(".start-sheet");
      await enter(process.env.LOAD_GOAL);
      await page.selectOption("#models", "deepseek");
      await click("apply");
      await page.waitForSelector("#modal[open]", {state: "hidden"});
      await page.press("#words", "Enter");
      await page.waitForSelector("#idea");
      await settled();
      assert.match(await page.innerText("#idea"), /4 个无刷电机[\s\S]*12V[\s\S]*尚未确认：电池供电、板外控制器/);
      assert.doesNotMatch(await page.innerText("#idea"), /核对已提交/);
      await click("partDialog");
      if (!await page.locator("#partQuery").isVisible())
        await page.locator("#modal details:has(#partQuery) summary").click();
      await page.fill("#partQuery", ADC);
      await page.click("[data-act=lookupParts][data-value=manual]");
      await page.waitForSelector(".parts-sheet article");
      await settled();
      await click("guide");
      await page.fill("#guideFields input", "需要同时工作");
      await page.click("#guideSubmit");
      await page.waitForSelector("#intake");
      await settled();
      assert.equal(count("preview"),14);
      assert.match(await page.innerText("#intake"), /需要同时工作/);
      assert.doesNotMatch(await page.innerText("body"), /NEVER DISPLAY/);
      assert.equal(await page.locator(".parts-sheet,#start").count(),0);
      await click("restorePrior");
      await page.waitForSelector(".parts-sheet article");
      assert.ok((await page.innerText(".parts-sheet")).includes(ADC));
      await click("restoreIntake");
      await page.waitForSelector("#intake");
      assert.equal(count("preview"),14);
      await click("retryBrief");
      await page.waitForSelector(".decided");
      await settled();
      assert.equal(await page.innerText(".decided li"),"使用方式：需要同时工作");
      assert.equal(count("find_parts"),2);
      assert.equal(count("start"),0);
      console.log("Schema failure: retained guided reply, previous candidates isolated, one explicit retry.");
    }
    assert.equal(count("preview"), LIVE_DIR ? 2 : 15);
    assert.deepEqual(errors, []);
    console.log(
      "Command handoff, manual-only confirmation, save/reopen, responsive modal passed. Starts:",
      count("start"),
    );
  } catch (e) {
    await diag.dump();
    await shot("failure");
    console.error(
      errors,
      await page.locator(".preview-error,#error").allTextContents(),
    );
    throw e;
  } finally {
    await browser.close();
  }
})();
