const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const diag = require('./ui_diagnostics.cjs');
(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-extensions']});
  const p = await browser.newPage();
  diag.watch(p);
  const errors=[];
  p.on('pageerror', e=>{errors.push(e.message);console.error(e.message);});
  p.setDefaultTimeout(16000);
  try {
    const host=process.env.MOCK_HOST==='1';
    const click = async (a) => p.locator(`[data-act=${a}]`).first().click();
    await p.goto(process.env.DESK_PAGE, { timeout: 30000 });
    await p.waitForSelector('.start-sheet', { timeout: 30000 });
    await click('settings');
    await p.selectOption('#models','deepseek');
    await click('apply');
    await p.waitForSelector('#modal[open]',{state:'hidden'});
    await p.fill('#words',process.env.INPUT_TEXT);
    await p.press('#words','Enter');
    await p.waitForSelector(host?'#start:enabled':'#start:disabled');
    assert.match(await p.innerText('#idea'), /121 BPM/);
    await p.fill('#words','速度改为 136 BPM');
    await p.press('#words','Enter');
    await p.waitForSelector(host?'#start:enabled':'#start:disabled');
    assert.match(await p.textContent('#idea'), /136 BPM/);
    assert.ok((await p.textContent('#idea')).includes(process.env.INPUT_TEXT));
    assert.match(await p.innerText('#idea'), /8 键，2 排/);
    assert.match(await p.innerText('#idea'), /外壳长宽 171.2 × 79.2 mm/);
    if (!host) {
      assert.match(await p.textContent('#idea'), /未找到嘉立创 EDA/);
      assert.equal(await p.locator('#next [data-act=folder]').count(), 0);
    } else {
      await p.click('#start');
      await p.waitForSelector('#next [data-act=folder]');
      await p.reload();
      await p.waitForSelector('#studyPreview');
      assert.match(await p.textContent('#idea'), /未导出制造文件/);
      assert.equal(await p.locator('[data-act=studyPage]').count(),7);
      await p.locator('[data-act=studyPage]').last().click();
    }
    await p.click(".new");
    await p.waitForSelector(".start-sheet");
    await click('settings');
    await p.selectOption('#models','deepseek');
    await click('apply');
    await p.waitForSelector('#modal[open]',{state:'hidden'});
    await p.waitForSelector("#workMode[data-mode=standard]:enabled");
    await p.fill("#words",process.env.INPUT_TEXT + "使用4颗MX机械轴体，配1U键帽，不要定位板。");
    await p.press("#words","Enter");
    await p.waitForSelector("#externalParts");
    assert.match(await p.innerText("#externalParts"), /MX 机械轴体 · 4 件/);
    assert.equal(await p.locator("#externalParts svg rect").count(),4);
    assert.equal(await p.locator("#start").count(),0);
    if (process.env.MODE_SCREEN) await p.screenshot({path:require("node:path").join(process.env.MODE_SCREEN,"mx.png")});
    await click("saveBrief");
    await p.waitForFunction(()=>sessionStorage.getItem("version")?.startsWith("idea-"));
    await p.reload();
    await p.waitForSelector("#externalParts");
    assert.match(await p.locator("#externalParts").first().textContent(),/键帽 · 4 件/);
    if (!host) {
      await click("externalStep");
      await p.waitForSelector("#chooseExternal");
      assert.equal(await p.locator("#externalChoices select").count(),2);
      assert.equal(await p.isChecked("#rememberModels"),false);
      await p.click("#chooseExternal");
      await p.waitForSelector("#externalResult:text('已取消')");
      await p.click("#modal [data-act=close]");
    }
    assert.deepEqual(errors,[]);
  } catch(e){await diag.dump(); console.error(await p.innerText('#log')); throw e;}
  finally {await browser.close();}
})();
