const {chromium}=require('playwright');
const assert=require('node:assert/strict'),path=require('node:path');
const diag=require('./ui_diagnostics.cjs');
(async()=>{
  const env=process.env, browser=await chromium.launch({channel:'chrome',headless:true});
  const page=await browser.newPage({viewport:{width:1550,height:930}}),errors=[],posts=[];
  diag.watch(page);
  page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{if(r.method()==='POST')posts.push(new URL(r.url()).pathname);});
  const click=a=>page.locator('[data-act='+a+']').first().click();
  const enter=async t=>{await page.fill('#words',t);await page.press('#words','Enter');};
  const shot=name=>page.screenshot({path:path.join(env.TEST_DIR,name+'.png')});
  try {
    page.setDefaultTimeout(12000);
    await page.goto(env.DESK_PAGE,{timeout:30000});await page.waitForSelector('.start-sheet',{timeout:30000});
    if(env.CAD){
      const [first,...more]=env.TEST_INPUT.split('；补充：');
      await enter(first);await page.selectOption("#models", "deepseek");
      await page.click('[data-page=tools]');
      const exe = await page.inputValue('#path-eda');
      assert.match(exe, /lceda-pro\.exe$/i);
      await page.fill('#path-eda','');
      await page.fill('#path-eda',exe);
      await page.click('[data-tool=eda][data-method=check]');
      await page.waitForSelector('#state-eda.ready:has-text("手动")');
      await click('apply');
      await page.waitForSelector('#modal[open]',{state:'hidden'});await page.press('#words','Enter');
      await page.waitForSelector('[data-act=prepareStudy]');console.log('First turn ready');
      for(const [i,detail] of more.entries()){
        await enter(detail);await page.locator('#idea .decided li').nth(i).waitFor();
        await page.waitForSelector('[data-act=prepareStudy]');
      }
      await click('partDialog');
      if(!await page.locator('#partQuery').isVisible())await page.locator('#modal details:has(#partQuery) summary').click();
      await page.fill('#partQuery','DRV8313DWP DRV8305NQPHPRQ1');
      await page.click('[data-act=lookupParts][data-value=manual]');
      await page.waitForSelector('.parts-sheet article',{timeout:90000});
      assert.equal(await page.locator('[data-act=prepareStudy]').first().innerText(),'生成 PCB 初版');
      assert.doesNotMatch(await page.innerText('#log'),/不能自动画完整板/);
      await shot('before');await enter('开始吧');await page.waitForSelector('#buildStudy');
      assert.equal(posts.filter(x=>x==='/api/start').length,0);await page.click('#buildStudy');
      console.log('Started CAD');
    }else await page.locator('.history').first().click();
    await page.waitForSelector('#studyPreview',{timeout:env.CAD?760000:12000});
    await page.locator('#studyPreview').evaluate(img=>img.decode());await shot('workbench');
    assert.equal(await page.locator('[data-act=studyPage]').count(),5);
    await page.click('[data-act=studyPage][data-value="4"]');
    await page.locator('#studyPreview').evaluate(img=>img.decode());await shot('sheet');
    await page.reload();await page.waitForSelector('#studyPreview');await click('resumeIdea');
    await page.waitForSelector('.parts-sheet');assert.equal(await page.locator('.decided li').count(),2);
    assert.equal(posts.filter(x=>x==='/api/start').length,env.CAD?1:0);
    assert.deepEqual(errors,[]);console.log('Preview, pages, reload and continuation passed');
  }catch(e){await diag.dump();await shot('failure');console.error(errors,posts.slice(-6),(await page.innerText('#log')).slice(-390));throw e;}
  finally{await browser.close();}
})();
