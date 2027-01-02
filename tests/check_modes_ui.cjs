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
  const p = await browser.newPage({ viewport: { width: 1440, height: 960 } }),
    errors = [],
    posts = [];
  diag.watch(p);
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("request", (r) => {
    if (r.method() === "POST") posts.push(new URL(r.url()).pathname);
  });
  const shot = async (name) => {
    if (!process.env.MODE_SCREEN) return;
    await p.mouse.move(2, 2);
    await p.evaluate(() => document.fonts.ready);
    await p.screenshot({
      path: path.join(process.env.MODE_SCREEN, name + ".png"),
    });
  };
  const click = async (act) =>
    p.locator(`[data-act=${act}]:visible`).first().click();
  const settings = () => p.click('.topbar [data-act="settings"]');
  const quick = async (mode) => {
    await p.click("#workMode");
    await p.click(`#modeList [data-value=${mode}]`);
    await p.waitForSelector(`#workMode[data-mode=${mode}]:enabled`);
  };
  const apply = async () => {
    await click("apply");
    await p.waitForSelector("#modal:not([open])", { state: "attached" });
  };
  const send = async (t) => {
    await p.fill("#words", t);
    await p.press("#words", "Enter");
  };
  const starts = () => posts.filter((x) => x === "/api/start").length;
  p.setDefaultTimeout(8000);
  try {
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector(".start-sheet", { timeout: 30000 });
    assert.match(await p.innerText(".start-sheet"), /模块.*底板/);
    assert.equal(
      await p.locator("#provider,#compose [data-act=settings]").count(),
      0,
    );
    assert.match(await p.innerText(".agent-head"), /未选模型/);
    assert.doesNotMatch(await p.innerText("body"), /离线|本地解析|本地整理/);
    await send("保留我输入的想法");
    await p.waitForSelector("#modal[open].settings-dialog");
    assert.equal(posts.filter((r) => r === "/api/preview").length, 0);
    assert.equal(
      await p
        .locator('#models option:checked:not([value=""]), #models option[value=local]')
        .count(),
      0,
    );
    assert.deepEqual(
      await p.locator('#models option:not([value=""])').allTextContents(),
      ["DeepSeek Flash"],
    );
    assert.ok(await p.isDisabled("#modelList [data-act=probe]"));
    assert.doesNotMatch(await p.innerText("#modal"), /离线|本地解析|不联网/);
    await shot("settings-1631");
    assert.equal(await p.locator(".work-choice").count(), 4);
    await p.click('[data-page=modes]');
    await shot("modes-settings");
    await p.check("input[value=super]");
    await p.keyboard.press("Escape");
    assert.match(await p.innerText("#workMode"), /常规模式/);
    await p.click("#workMode");
    assert.match(await p.innerText("#modeList"), /微调模式/);
    assert.doesNotMatch(await p.innerText("#modeList"), /教学/);
    await shot("modes-1631");
    await p.keyboard.press("ArrowDown");
    await p.keyboard.press("ArrowDown");
    await p.keyboard.press("Enter");
    await p.waitForSelector("#workMode[data-mode=tune]:enabled");
    assert.match(await p.innerText(".start-sheet"), /原版/);
    assert.equal(await p.inputValue("#words"), "保留我输入的想法");
    await settings();
    assert.ok(await p.isChecked("input[value=tune]"));
    assert.match(await p.innerText("#pane-modes .instructions"), /微调模式/);
    assert.ok(await p.isDisabled("[data-allow=step]"));
    assert.ok(await p.isDisabled("[data-allow=auto]"));
    await click("editModel");
    await p.selectOption("#apiFormat", "llama");
    assert.ok(await p.isVisible("#llamaHelp"));
    assert.equal(await p.inputValue("#apiThinking"), "auto");
    await p.selectOption("#apiThinking", "on");
    await p.fill("#apiBase", "http://localhost:8080/v1");
    assert.match(await p.getAttribute("#apiBase", "placeholder"), /127\.0\.0\.1/);
    await p.fill("#apiModel", "local-test");
    await apply();
    await settings();
    await p.click('#connectionInfo [data-act="editModel"]');
    assert.equal(await p.inputValue("#apiThinking"), "on");
    await p.selectOption("#apiFormat", "chat");
    assert.ok(await p.isHidden("#llamaHelp"));
    assert.ok(await p.isVisible("#chatHelp"));
    await p.fill("#apiBase", "https://models.example.invalid/v1");
    assert.ok(await p.isHidden("#chatHelp"));
    await p.fill("#apiModel", "demo-instruct");
    await p.fill("#apiLabel", "实验室模型");
    await shot("connection-1631");
    await p.fill("#apiKey", "fake-local-model-value");
    await p.check("#remember");
    await click("probe");
    await p.waitForSelector('#prefFeedback:has-text("连接通过")');
    await apply();
    await p.reload();
    await p.waitForSelector("#workMode[data-mode=tune]");
    await settings();
    assert.match(await p.inputValue("#models"), /^api-/);
    await p.click('#connectionInfo [data-act="editModel"]');
    assert.equal(await p.inputValue("#apiKey"), "");
    await p.keyboard.press("Escape");
    await send(process.env.GOAL);
    await p.waitForSelector(".mode-sheet.tune");
    await click("guide");
    await p.fill("#guideFields input >> nth=0", "振动");
    await p.keyboard.press("Escape");
    await p.fill("#words", "暂不发送");
    await quick("pro");
    assert.equal(await p.inputValue("#words"), "暂不发送");
    await click("guide");
    assert.equal(await p.inputValue("#guideFields input >> nth=0"), "振动");
    await p.keyboard.press("Escape");
    await click("new");
    await quick("super");
    await send(process.env.GOAL);
    await p.waitForSelector(".pilot");
    await p.waitForTimeout(280);
    await click("stopPilot");
    await p.waitForSelector('#log:has-text("任务已停止")');
    assert.equal(starts(), 0);
    await settings();
    await p.click('#connectionInfo [data-act="editModel"]');
    await click("removeModel");
    await click("removeModel");
    await p.waitForSelector("#modal:not([open])", { state: "attached" });
    assert.match(await p.innerText(".agent-head"), /未选模型/);
    assert.ok(await p.isHidden("#autoPermit"));
    assert.equal(await p.inputValue("#words"), process.env.GOAL);
    const oldCount = posts.filter((r) => r === "/api/preview").length;
    await send(process.env.BOARD);
    await p.waitForSelector("#modal[open].settings-dialog");
    assert.equal(await p.inputValue("#models"), "");
    assert.equal(await p.locator('#models option[value^="api-"]').count(), 0);
    assert.ok(await p.isDisabled("#modelList [data-act=probe]"));
    await p.selectOption("#models", "deepseek");
    await apply();
    assert.equal(await p.inputValue("#words"), process.env.BOARD);
    assert.equal(posts.filter((r) => r === "/api/preview").length, oldCount);
    assert.equal(await p.locator("#start").count(), 0);
    assert.ok(await p.isVisible("#autoPermit"));
    assert.ok(!(await p.isChecked("#autoDraw")));
    await click("new");
    await quick("tune");
    await send("加一个串口");
    await p.waitForSelector('#log:has-text("还没有选择原版")');
    assert.equal(await p.locator("#start").count(), 0);
    await click("new");
    await send("做一块先分压再低通的信号调理板");
    await p.waitForSelector("#start");
    assert.match(await p.innerText(".mode-sheet.tune"), /修改设计草案/);
    await shot("tune-preview");
    await quick("pro");
    assert.equal(await p.locator("#start").count(), 0);
    assert.match(await p.inputValue("#words"), /分压/);
    const beforeLayers = await p.inputValue("#words");
    for (const n of [4, 6, 8]) {
      await p.click(`[data-act=targetLayers][data-value="${n}"]`);
      assert.equal(await p.inputValue("#words"), n + " 层 PCB，" + beforeLayers);
    }
    await shot("pro-board");
    await send("4/6层去耦板");
    await p.waitForSelector('#next [data-act=pickDetail]:has-text("6 层 PCB")');
    await p.click('#next [data-act=pickDetail]:has-text("6 层 PCB")');
    assert.equal(await p.inputValue("#words"), "改为 6 层 PCB");
    await p.press("#words", "Enter");
    await p.waitForSelector('.mode-sheet:has-text("目标 PCB · 6 层")');
    await click("designOutline");
    await p.waitForSelector("#buildStudy");
    assert.match(await p.innerText("#modal"), /6 层 PCB 初版/);
    assert.equal(await p.locator("[data-act=prepareStudy],[data-act=inputStudy]").count(), 0);
    assert.equal(starts(), 0);
    await shot("pro-confirm");
    await p.keyboard.press("Escape");
    if (process.env.MODE_FREECAD) {
      await p.click("[data-act=open][data-value=station-20261214-120000-11111111]");
      await p.waitForSelector("[data-act=boardStep]");
      await settings();
      await p.click("[data-page=tools]");
      const python = await p.inputValue("#path-freecad");
      assert.match(python, /python\.exe$/i);
      await p.fill("#path-freecad", "");
      await p.fill("#path-freecad", python);
      await p.click("[data-tool=freecad][data-method=check]");
      await p.waitForSelector('#state-freecad.ready:has-text("手动")');
      await apply();
      await click("boardStep");
      await click("exportStep");
      await p.waitForSelector("#stepResult a");
      assert.match(await p.innerText("#stepResult"), /4 孔/);
      await shot("freecad-1631");
      const [download] = await Promise.all([
        p.waitForEvent("download"),
        p.click("#stepResult a"),
      ]);
      assert.ok(download.suggestedFilename().endsWith(".step"));
      await p.keyboard.press("Escape");
    }
    await click("new");
    await quick("super");
    await send(process.env.BOARD);
    await p.waitForSelector("#start");
    assert.equal(starts(), 0);
    await click("new");
    await p.check("#autoDraw");
    await send(process.env.BOARD);
    await p.waitForSelector('.pilot:has-text("秒后提交")');
    await shot("pilot-1631");
    await click("stopPilot");
    await p.waitForSelector('#log:has-text("已停止自动绘图")');
    assert.equal(starts(), 0);
    await click("new");
    assert.ok(!(await p.isChecked("#autoDraw")));
    for (const width of [1366, 960, 760, 390, 320]) {
      await p.setViewportSize({ width, height: 760 });
      await settings();
      await click("editModel");
      for (const sel of ["#modal", ".preferences", ".editor"]) {
        assert.ok(
          await p
            .locator(sel)
            .evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
          `${sel}:${width}`,
        );
      }
      await p.keyboard.press("Escape");
      await p.click("#workMode");
      const box = await p.locator("#modeList").boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0);
      await p.keyboard.press("Escape");
    }
    await p.setViewportSize({ width: 1440, height: 960 });
    await p.check("#autoDraw");
    await send(process.env.BOARD);
    await p.waitForRequest((r) => r.url().endsWith("/api/start"));
    await p.waitForSelector('#next:has-text("模拟结束")');
    assert.equal(starts(), 1);
    assert.deepEqual(errors, []);
    console.log(
      "Modes: settings, profiles, probe, persistence, keyboard, guide preservation, fine-tuning, pro layer choice, super stop and one-shot dispatch passed",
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
