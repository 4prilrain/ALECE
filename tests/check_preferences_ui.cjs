const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
const diag = require("./ui_diagnostics.cjs");
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const p = await browser.newPage({ viewport: { width: 1440, height: 960 } });
  diag.watch(p);
  p.setDefaultTimeout(6000);
  const errors = [],
    previews = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("request", (r) => {
    if (r.url().endsWith("/api/preview")) previews.push(r.postDataJSON());
  });
  const shot = async (name) => {
    if (!process.env.MODE_SCREEN) return;
    await p.mouse.move(1, 1);
    await p.screenshot({
      path: path.join(process.env.MODE_SCREEN, name + ".png"),
    });
  };
  const open = () => p.click(".topbar [data-act=settings]");
  const pane = (name) => p.click(`[data-page=${name}]`);
  const checkDownloads = async (english) => {
    const links = await p.locator("#pane-tools a").evaluateAll((anchors) =>
      anchors.map((link) => {
        const entry = link.closest(".tool-entry");
        return [
          entry.querySelector("input").id,
          entry.querySelector(".pref-subhead b").innerText.trim(),
          link.getAttribute("href"),
        ];
      }),
    );
    assert.deepEqual(links, [
      ["path-eda", english ? "LCEDA Pro" : "嘉立创 EDA 专业版", "https://lceda.cn/page/download"],
      ["path-freecad", "FreeCAD", english
        ? "https://www.freecad.org/download/"
        : "https://www.freecad.org/zh/download/"],
      ["path-platformio", "PlatformIO", "https://platformio.org/install/cli"],
    ]);
  };
  const apply = async () => {
    await p.click("#modal [data-act=apply]");
    await p.waitForSelector("#modal[open]", { state: "hidden" });
  };
  try {
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector(".start-sheet", { timeout: 30000 });
    assert.equal(
      await p
        .locator(".topbar")
        .evaluate((el) => getComputedStyle(el).backgroundColor),
      "rgb(0, 107, 50)",
    );
    await shot("workspace");
    await p.fill("#words", "保留这段想法");
    await open();
    await pane("controllers");
    const models = () => p.locator("#mcuList b").allTextContents();
    const defaults = ["ESP32-C3-MINI-1-H4X", "ESP32-S3-WROOM-1-N16R8", "STM32F103C8T6", "RP2040", "NRF52840-QIAA-F-R7"];
    assert.deepEqual(await models(), defaults);
    assert.equal(await p.innerText("[data-page=controllers]"), "器件优选");
    const group = (key) => p.selectOption("#partCategory", key);
    assert.equal(await p.locator("#partCategory option").count(), 17);
    assert.equal(await p.locator(".part-source").count(), 5);
    assert.match(await p.innerText("#mcuList"), /C41349510/);
    assert.match(await p.innerText("#mcuList"), /C2913202/);
    await shot("controllers");
    await group("audio");
    assert.deepEqual(await models(), ["MAX98357AETE+T", "ES8311"]);
    assert.match(await p.innerText("#mcuList"), /C910544/);
    assert.equal(await p.locator(".part-source").first().getAttribute("href"), "https://item.szlcsc.com/978950.html");
    await shot("audio");
    await p.uncheck('[data-mcu="0"]');
    await p.click('[data-remove-mcu="1"]');
    await p.fill("#mcuName", "pcm5102a");
    await p.fill("#partCode", "C8734");
    await p.press("#mcuName", "Enter");
    assert.match(await p.innerText("#prefFeedback"), /绑定/);
    await p.fill("#partCode", "");
    await p.press("#mcuName", "Enter");
    await group("sensors");
    assert.deepEqual(await models(), ["BME280", "BH1750FVI-TR", "LSM6DS3TR-C"]);
    assert.match(await p.innerText("#mcuList"), /C92489/);
    assert.equal(await p.locator(".part-source").first().getAttribute("href"), "https://item.szlcsc.com/93682.html");
    await shot("sensors");
    await p.uncheck('[data-mcu="0"]');
    await p.click('[data-remove-mcu="1"]');
    await p.fill("#mcuName", "ch340c");
    await p.press("#mcuName", "Enter");
    assert.match(await p.innerText("#prefFeedback"), /通信接口/);
    await p.fill("#mcuName", "tmp117aidrvr");
    await p.press("#mcuName", "Enter");
    await group("controllers");
    await p.uncheck('[data-mcu="0"]');
    await p.click('[data-remove-mcu="3"]');
    await p.fill("#mcuName", "esp32-s3");
    await p.press("#mcuName", "Enter");
    assert.match(await p.innerText("#prefFeedback"), /已在/);
    await p.fill("#mcuName", "esp32-c6");
    await p.click("#mcuAdd button");
    await pane("models");
    await p.selectOption("#models", { label: "实验室模型" });
    await shot("models");
    await pane("modes");
    await shot("permissions");
    assert.ok(await p.isChecked("[data-allow=step]"));
    assert.ok(await p.isDisabled("[data-allow=auto]"));
    await p.uncheck("[data-allow=step]");
    await p.click("[data-pref=reset]");
    assert.ok(await p.isChecked("[data-allow=step]"));
    await p.check("input[value=super]");
    await p.click("[data-pref=new]");
    await p.fill("#modeName", "手焊优先");
    await p.fill("#modePrompt", "元件封装应易于手焊。");
    await p.uncheck("[data-allow=parts]");
    assert.ok(await p.isDisabled("[data-allow=auto]"));
    assert.ok(!(await p.isChecked("[data-allow=auto]")));
    await p.uncheck("[data-allow=step]");
    await pane("tools");
    await checkDownloads(false);
    await p.click("[data-tool=eda][data-method=search]");
    await p.waitForSelector("[data-tool=eda][data-method=browse]:enabled");
    await shot("tools");
    await p.fill("#path-eda", "bad-path");
    await p.click("#diagnose");
    assert.match(await p.innerText("#prefFeedback"), /先应用设置/);
    await p.click("[data-tool=eda][data-method=check]");
    await p.waitForSelector("#prefFeedback.failed");
    await p.click("[data-tool=eda][data-method=browse]");
    await p.waitForSelector("#state-eda.ready");
    assert.equal(await p.inputValue("#path-eda"), process.env.TOOL_TEST);
    await pane("general");
    await shot("general-defaults");
    const thirdParty = "#general-third-party";
    assert.ok(await p.isChecked(thirdParty));
    await p.uncheck(thirdParty);
    await p.selectOption("#general-language", "en");
    await p.selectOption("#general-send", "ctrl");
    await p.selectOption("#general-text", "large");
    await shot("general");
    await pane("modes");
    assert.match(await p.inputValue("#modePrompt"), /易于手焊/);
    await p.locator("#pane-modes").evaluate((el) => (el.scrollTop = 0));
    await shot("custom");
    await apply();
    assert.equal(await p.inputValue("#words"), "保留这段想法");
    assert.equal(await p.getAttribute("html", "lang"), "en");
    assert.equal(
      await p.locator("#words").evaluate((el) => getComputedStyle(el).fontSize),
      "16px",
    );
    assert.equal(await p.innerText(".new"), "New project");
    assert.ok(await p.isHidden("#autoPermit"));
    await p.reload();
    await p.waitForSelector("#workMode[data-mode^=custom-]");
    await shot("english");
    assert.match(await p.innerText("#workMode"), /手焊优先/);
    await open();
    await pane("controllers");
    assert.deepEqual(await models(), [...defaults.filter((m) => m !== "RP2040"), "ESP32-C6"]);
    assert.ok(!(await p.isChecked('[data-mcu="0"]')));
    await p.check('[data-mcu="0"]');
    await p.click("#mcuReset");
    assert.deepEqual(await models(), defaults);
    assert.equal(await p.innerText("[data-page=controllers]"), "Preferred parts");
    await group("audio");
    assert.equal(await p.innerText("#partGroupName"), "Audio");
    assert.match(await p.innerText("#mcuList"), /mono class-D/);
    assert.deepEqual(await models(), ["MAX98357AETE+T", "PCM5102A"]);
    assert.ok(!(await p.isChecked('[data-mcu="0"]')));
    await group("sensors");
    const editedSensors = ["BME280", "LSM6DS3TR-C", "TMP117AIDRVR"];
    assert.deepEqual(await models(), editedSensors);
    assert.ok(!(await p.isChecked('[data-mcu="0"]')));
    await p.click("#mcuReset");
    assert.ok((await models()).includes("BH1750FVI-TR"));
    assert.equal(await p.innerText("[data-page=modes]"), "Work modes");
    await pane("general");
    assert.ok(!(await p.isChecked(thirdParty)));
    await p.click(".source-list summary");
    for (const host of ["documentation.espressif.com", "docs.espressif.com", "prodocs.lceda.cn", "www.st.com"])
      assert.ok(await p.locator(`.source-list a[href^="https://${host}/"]`).count());
    await pane("tools");
    await checkDownloads(true);
    assert.equal(await p.inputValue("#path-eda"), process.env.TOOL_TEST);
    await p.click("#diagnose");
    await p.waitForSelector("#healthResult .health-line");
    assert.match(await p.innerText("#healthResult"), /Help responded/);
    assert.deepEqual(await p.locator("#healthResult .health-line b").allTextContents(), [
      "Workspace", "Settings", "Model", "LCEDA Pro", "EDA CLI", "PlatformIO", "Gerbonara",
      "Blender", "pySerial", "ngspice", "FreeCAD",
    ]);
    assert.ok(!(await p.innerText("#healthResult")).includes(process.env.TOOL_TEST));
    await shot("diagnostics");
    await pane("modes");
    await p.click("[data-pref=remove]");
    await p.keyboard.press("Escape");
    await p.click("#workMode");
    await p.click("#modeList [data-value=standard]");
    await p.waitForSelector("#workMode[data-mode=standard]:enabled");
    await p.click("#workMode");
    await p.click("#modeList [data-value^=custom-]");
    await p.waitForSelector("#workMode[data-mode^=custom-]:enabled");
    await p.fill("#words", process.env.GOAL);
    await p.press("#words", "Enter");
    assert.equal(previews.length, 0);
    assert.match(await p.inputValue("#words"), /\n$/);
    await p.press("#words", "Control+Enter");
    await p.waitForSelector("#idea");
    assert.match(previews[0].work_mode, /^custom-/);
    await p.click(".new");
    await open();
    await pane("controllers");
    assert.ok(!(await p.isChecked('[data-mcu="0"]')));
    assert.ok((await models()).includes("ESP32-C6"));
    await p.click("#mcuReset");
    await group("sensors");
    assert.deepEqual(await models(), editedSensors);
    await p.click("#mcuReset");
    await pane("models");
    await p.selectOption("#models", { label: "本机模型" });
    await pane("tools");
    await p.click("[data-tool=eda][data-method=reset]");
    await p.waitForSelector("[data-tool=eda][data-method=reset]", {
      state: "hidden",
    });
    await pane("modes");
    await p.click("[data-pref=remove]");
    await p.check("input[value=standard]");
    await pane("general");
    assert.ok(!(await p.isChecked(thirdParty)));
    await p.check(thirdParty);
    await p.selectOption("#general-language", "zh-CN");
    await p.selectOption("#general-send", "enter");
    await apply();
    await p.fill("#words", process.env.GOAL);
    await p.press("#words", "Enter");
    await p.waitForSelector("#idea");
    assert.notEqual(previews[0].provider, previews[1].provider);
    await open();
    await pane("general");
    assert.ok(await p.isChecked(thirdParty));
    await p.click(".source-list summary");
    for (const width of [960, 760, 390, 320]) {
      await p.setViewportSize({ width, height: 720 });
      for (const page of ["models", "modes", "controllers", "tools", "experimental", "general"]) {
        await pane(page);
        for (const sel of [
          "#modal",
          ".preferences",
          `.pref-page#pane-${page}`,
          ".pref-foot",
        ]) {
          assert.ok(
            await p
              .locator(sel)
              .evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
            `${width} ${sel}`,
          );
        }
        if (page === "controllers") {
          await group("battery");
          if (width === 390) await shot("mobile-battery");
          assert.ok(await p.locator("#pane-controllers").evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
          await group("connectors");
          if (width === 390) await shot("mobile-connectors");
          assert.ok(await p.locator("#pane-controllers").evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
        }
        if (width === 390 && page === "tools") await shot("mobile-tools");
      }
    }
    assert.deepEqual(errors, []);
    console.log(
      "Preferences: dropdown dispatch, model prompts, custom mode CRUD, tool paths, locale, keyboard and four viewport widths passed",
    );
  } catch (err) {
    await diag.dump();
    await shot("preferences-failure");
    console.error(errors, await p.locator("#prefFeedback").allTextContents());
    throw err;
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
