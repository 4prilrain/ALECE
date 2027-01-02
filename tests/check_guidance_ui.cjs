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
  const p = await browser.newPage({ viewport: { width: 1440, height: 960 } });
  diag.watch(p);
  const errors = [],
    posts = [];
  const click = (a) => p.locator(`[data-act=${a}]`).first().click();
  const guide = () => click("guide");
  const step = (index) => p.locator("#guideFields fieldset").nth(index);
  const shot = async (id) => {
    if (!process.env.GUIDE_SCREEN) return;
    await p.waitForSelector("#error", { state: "hidden", timeout: 9500 });
    await p.mouse.move(13, 15);
    await p.evaluate(() => document.fonts.ready);
    await p.screenshot({
      path: path.join(process.env.GUIDE_SCREEN, id + ".png"),
    });
  };
  const previews = () => posts.filter((x) => x === "/api/preview").length;
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("request", (r) => {
    if (r.method() === "POST") posts.push(new URL(r.url()).pathname);
  });
  p.setDefaultTimeout(6500);
  try {
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector(".start-sheet", { timeout: 30000 });
    assert.doesNotMatch(await p.innerText("body"), /采集卡|八通道|MS\/s|kS\/s/);
    assert.equal(await p.locator("#projects [data-act=open]").count(), 0);
    assert.doesNotMatch(await p.innerText("#projects"), /示例工程|Examples/);
    await shot("home-161");
    await p.click(".route");
    assert.equal(await p.inputValue("#words"), "");
    await p.fill("#words", process.env.GOAL);
    await p.locator(".route").last().click();
    assert.equal(await p.inputValue("#words"), process.env.GOAL);
    assert.equal(previews(), 0);
    await p.fill("#words", process.env.GOAL);
    await p.press("#words", "Enter");
    await p.waitForSelector("#modal[open].settings-dialog");
    assert.match(await p.innerText("#prefNote"), /尚未发送/);
    assert.equal(await p.locator("#idea,#start").count(), 0);
    assert.equal(previews(), 0);
    await p.selectOption("#models", "deepseek");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    assert.equal(await p.inputValue("#words"), process.env.GOAL);
    assert.equal(previews(), 0);
    await p.press("#words", "Enter");
    await p.waitForSelector('[data-act="guide"]');
    assert.equal(await p.innerText("#idea h2"), process.env.GOAL);
    assert.equal(await p.locator(".clarifications li").count(), 3);
    assert.equal(await p.locator('[data-act="partDialog"]').count(), 0);
    assert.equal(await p.isVisible(".system-flow"), false);
    await p.click(".engineering summary");
    await p.waitForSelector(".system-flow");
    await p.click(".engineering summary");
    await click("correct");
    assert.ok(
      await p.locator("#words").evaluate((e) => e === document.activeElement),
    );
    await shot("outline-161");
    await guide();
    assert.ok(await p.isDisabled("#guideSubmit"));
    assert.equal(
      await p.locator('#guideFields [aria-pressed="true"]').count(),
      0,
    );
    await step(0).locator('[data-pick="0"]').click();
    await shot("choices-161");
    await step(1).locator("input").fill("字".repeat(501));
    assert.ok(await p.isEnabled("#guideSubmit"));
    assert.equal(await step(1).locator("input").inputValue(), "字".repeat(501));
    await step(1).locator("input").fill("坐下工作时开始");
    await step(2).locator('[data-pick="1"]').click();
    await step(2).locator("[data-later]").click();
    assert.doesNotMatch(
      await p.innerText("#guideSummary"),
      /使用地点|声音|振动/,
    );
    for (const width of [1440, 1024, 760, 390]) {
      await p.setViewportSize({ width, height: 850 });
      assert.equal(
        await p.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        0,
      );
      assert.equal(
        await p
          .locator("#modal")
          .evaluate((e) => e.scrollWidth - e.clientWidth),
        0,
      );
    }
    await p.setViewportSize({ width: 1440, height: 960 });
    await p.keyboard.press("Escape");
    await p.fill("#words", "暂时不提交的补充");
    await guide();
    assert.equal(previews(), 1);
    assert.equal(await step(1).locator("input").inputValue(), "坐下工作时开始");
    await p.click("#guideSubmit");
    await p.waitForSelector('#log[aria-busy="true"]');
    await p.waitForFunction(() =>
      document.querySelector("#next").textContent.includes("1 秒"),
    );
    await p.waitForSelector(".preview-error");
    assert.doesNotMatch(await p.innerText(".preview-error"), /超时|重试|重新发送/);
    assert.match(await p.textContent(".preview-error + details"), /超时/);
    assert.doesNotMatch(await p.innerText("#log"), /private upstream/);
    assert.equal(previews(), 2);
    assert.equal(await p.inputValue("#words"), "暂时不提交的补充");
    await guide();
    assert.equal(await step(0).locator("input").inputValue(), "亮起一盏小灯");
    await p.click("#guideSubmit");
    await p.waitForSelector(".decided");
    assert.equal(await p.inputValue("#words"), "暂时不提交的补充");
    assert.equal(await p.locator(".clarifications li").count(), 1);
    assert.equal(await p.locator("#start").count(), 0);
    await p.fill("#words", "");
    await click("saveBrief");
    await p.waitForSelector(".history");
    await p.waitForSelector('#log[aria-busy="false"]');
    await p.reload();
    await p.waitForSelector(".decided");
    assert.equal(await p.locator(".clarifications li").count(), 1);
    await guide();
    await step(0).locator('[data-pick="1"]').click();
    await p.click("#guideSubmit");
    await p.selectOption("#models", "deepseek");
    await click("apply");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
    assert.equal(previews(), 3);
    await guide();
    assert.equal(await step(0).locator("input").inputValue(), "会随身带着");
    await p.click("#guideSubmit");
    await p.waitForSelector(".decided li:nth-child(2)");
    assert.match(
      await p.innerText(".decided"),
      /坐下工作时开始[\s\S]*会随身带着/,
    );
    assert.equal(await p.locator("#start, [data-act=guide]").count(), 0);
    assert.equal(previews(), 4);
    await click("new");
    assert.equal(await p.inputValue("#words"), "");
    assert.doesNotMatch(
      await p.innerText("body"),
      /坐下工作时开始.*会随身带着/,
    );
    const nextIdea = "想在厨房里隔着手套也能翻菜谱。";
    await p.fill("#words", nextIdea);
    await p.press("#words", "Enter");
    await p.waitForSelector('[data-act="saveNote"]');
    assert.equal(await p.inputValue("#words"), nextIdea);
    assert.doesNotMatch(await p.innerText(".preview-error"), /字段|重试|重新发送/);
    assert.match(await p.textContent(".preview-error + details"), /字段/);
    assert.equal(await p.locator(".history").count(), 1);
    await click("saveNote");
    await p.waitForSelector("#idea");
    assert.equal(await p.innerText("#idea h2"), nextIdea);
    assert.match(await p.innerText("#idea"), /仅保存了这段文字/);
    assert.equal(
      await p.locator("#idea li,#next [data-act=guide],#start").count(),
      0,
    );
    assert.equal(await p.locator(".history").count(), 2);
    assert.equal(previews(), 5);
    assert.equal(posts.filter((r) => r === "/api/save_note").length, 1);
    await click("new");
    await p.fill("#words", process.env.STORY);
    await p.press("#words", "Enter");
    await p.waitForSelector(".discrepancy");
    assert.match(await p.innerText(".discrepancy"), /按图案.*|按压图案/);
    assert.match(await p.innerText(".discrepancy"), /卡片/);
    assert.equal(
      await p.locator("#start,[data-act=guide],[data-act=partDialog]").count(),
      0,
    );
    await shot("alignment-162");
    await click("saveBrief");
    await p.locator(".history").nth(2).waitFor();
    await p.waitForSelector('#log[aria-busy="false"]');
    assert.equal(previews(), 6);
    await p.fill("#words", "暂时不发送");
    await click("recheck");
    await p.waitForSelector("[data-act=guide]");
    assert.equal(await p.inputValue("#words"), "暂时不发送");
    assert.equal(await p.innerText("#idea h2"), process.env.STORY);
    assert.equal(await p.locator(".discrepancy").count(), 0);
    assert.equal(previews(), 7);
    await click("new");
    await p.fill("#words", process.env.BUTTONS);
    await p.press("#words", "Enter");
    await p.waitForSelector(".circuit-tests");
    assert.match(
      await p.innerText(".circuit-tests"),
      /本地纠正[\s\S]*4 种组合/,
    );
    assert.equal(await p.locator(".dc-table tbody tr").count(), 4);
    assert.match(
      await p.innerText(".dc-table tbody tr:last-child"),
      /同时按下 SW1 \+ SW2\s+0 V\s+0 V/,
    );
    await shot("dc-162");
    assert.equal(previews(), 8);
    await click("new");
    await p.fill("#words", "想看温湿度，还想把数据传到电脑");
    await p.press("#words", "Enter");
    await p.click("#next [data-act=answer][data-value=yes]");
    await p.waitForSelector(".preview-error");
    assert.doesNotMatch(await p.innerText(".preview-error"), /无法连接模型服务|重试|重新发送/);
    assert.match(await p.textContent(".preview-error + details"), /无法连接模型服务/);
    assert.equal(await p.locator("#next [data-act=answer]").count(), 2);
    assert.equal(await p.locator("#start, #idea").count(), 0);
    assert.equal(previews(), 10);
    await click("new");
    await p.fill("#words", "给我一个STM32开发板，要能控制28步进电机的那种。");
    await p.press("#words", "Enter");
    await p.waitForSelector("[data-act=pickDetail]");
    assert.match(await p.innerText("#log"), /型号或尺寸/);
    assert.equal(await p.locator("#start, #idea, .preview-error").count(), 0);
    assert.equal(await p.inputValue("#words"), "");
    await click("pickDetail");
    assert.equal(await p.inputValue("#words"), "28 是步进电机的规格，不是数量");
    assert.equal(previews(), 11);
    await p.fill("#words", "一台，电机铭牌是28BYJ-48");
    await p.press("#words", "Enter");
    await p.waitForSelector("#idea");
    assert.match(await p.innerText("#idea"), /STM32开发板[\s\S]*一台，电机铭牌是28BYJ-48/);
    assert.equal(previews(), 12);
    assert.ok(
      !posts.some((r) =>
        [
          "/api/start",
          "/api/find_parts",
          "/api/prepare_sheet",
          "/api/prepare_pads",
        ].includes(r),
      ),
    );
    assert.deepEqual(errors, []);
    console.log(
      "Guidance: proposal drift, recheck, local graph repair, options, deferral, timeout, save/reopen, mobile widths and zero CAD calls passed",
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
