const { chromium } = require('playwright');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-extensions']});
  const p = await browser.newPage();
  const errors=[];
  p.on('pageerror', e=>{errors.push(e.message);console.error(e.message);});
  p.setDefaultTimeout(16000);
  try {
    const host=process.env.MOCK_HOST==='1';
    const click = async (a) => p.locator(`[data-act=${a}]`).first().click();
    await p.goto(process.env.DESK_PAGE);
    await p.waitForSelector('.start-sheet');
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
    assert.match(await p.textContent('#idea'), /耳机别外放/);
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
    assert.deepEqual(errors,[]);
  } catch(e){console.error(await p.innerText('#log')); throw e;}
  finally {await browser.close();}
})();
