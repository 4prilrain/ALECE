"use strict";
const {chromium} = require("playwright");
const assert = require("node:assert/strict");

(async () => {
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1180,height:740}});
    page.setDefaultTimeout(7000);
    const errors = [], posts = [];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{if (r.method()==="POST") posts.push(new URL(r.url()).pathname)});
    await page.goto(process.env.DESK_PAGE);
    const model = 'BOARD_MODEL_WITH_LONG_SUFFIX_2B&<tspan>42</tspan>';
    const details = await page.evaluate(name=>{
      const holder = document.createElement("div");
      holder.innerHTML = boardMap({
        board:{parts:[{ref:"U1",at:[400,200],label:[600,200],pins:[[420,200]]}],
          lines:[],holes:[],vias:[]},
        proposal:{board_mm:[35,20]},
        materials:[{refs:["U1"],model:name,value:"MCU",footprint:"QFN"}]
      });
      const symbol = holder.querySelector(".part");
      return [symbol.querySelector(".silk").textContent,symbol.querySelector("title").textContent,
        symbol.getAttribute("aria-label"),symbol.querySelectorAll("tspan").length];
    },model);
    assert.deepEqual(details,[model,"U1 · "+model+" · MCU","U1 · "+model+" · MCU",0]);
    assert.equal(await page.evaluate(()=>poseText([8.00001,1.93528,17.246])),
      "(8.00001, 1.93528 mm) 17.246°");
    const labels = await page.evaluate(()=>{
      const make = (x,y,i) => ({x,y,number:String(i),rotation:45,shape:["RECT",8,14]});
      const around = [make(-60,0,1),make(60,0,2),make(0,-60,3),make(0,60,4)];
      return [around,[...around,make(0,0,5)]].map(pads=>{
        const root = document.createElement("div");
        root.innerHTML=padDrawing({ref:"J2",pads},pads[0]);
        return root.querySelector("text")?.textContent || "";
      });
    });
    assert.deepEqual(labels,["J2.1",""]);
    const words="检查所有命名和孔位。".repeat(180)+"尾句";
    await page.fill("#words",words);
    assert.equal(await page.inputValue("#words"),words);
    const modes=async()=>{
      await page.click('[data-act="settings"]');
      await page.click('[data-page="modes"]');
    };
    await modes();
    for(let n=0;n<12;n++)await page.click('[data-pref="new"]');
    const name="接口设计与引脚复核".repeat(4),prompt=words.repeat(3);
    await page.fill("#modeName",name);
    await page.fill("#modePrompt",prompt);
    await page.click('[data-act="apply"]');
    await page.waitForSelector(".preferences",{state:"hidden"});
    await modes();
    assert.equal(await page.inputValue("#modeName"),name);
    assert.equal(await page.inputValue("#modePrompt"),prompt);
    assert.equal(await page.locator('[name="work-mode"]').count(),16);
    await page.click('[data-page="models"]');
    await page.locator('[data-act="editModel"]').first().click();
    const input = page.locator("#apiKey");
    await input.fill("z".repeat(2049));
    assert.equal((await input.inputValue()).length,2049);
    await input.fill("");
    await page.click('[data-act="backModels"]');
    await page.click('.pref-foot [data-act="close"]');
    await page.click("#openPcbReview");
    const poison='<img src="never" id="foreign">';
    const board={schema:"alece.pcb/1",units:"mm",layers:2,
      gaps:Array.from({length:358},(_,i)=>"缺口"+i+poison),
      components:Array.from({length:347},(_,i)=>({
        ref:"SENSOR"+(i+1),code:"C12",mpn:"SYN1",
        pads:[{kind:"smd",id:"1",size:[1,1]}]
      }))};
    const rules={drawings:[{code:"C12",mpn:"SYN1",source:"核对"+poison,
      pads:{"*":{kind:"smd",width:[0.2,0.7],height:[0.5,1.5]}}}]};
    const file = data=>({name:"new-board.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(data))});
    await page.setInputFiles("#pcbInput",file(board));
    await page.locator("#pcbReviewForm details summary").click();
    await page.setInputFiles("#pcbRules",file(rules));
    await page.click('#pcbReviewForm button[type="submit"]');
    await page.waitForSelector("#savePcbReport");
    for(const [name,end] of Object.entries({blocked:"SENSOR347",pending:"缺口357",checked:"SENSOR347",sources:"SENSOR347"})){
      const area =page.locator('[data-report="'+name+'"]');
      if(!await area.evaluate(el=>el.open))await area.locator("summary").click();
      const next=area.getByRole("button",{name:"下一页"}),back=area.getByRole("button",{name:"上一页"});
      assert(await back.isDisabled());
      assert(await next.isEnabled());
      let seen=await area.locator("li").count();
      while(await next.isEnabled()){
        await next.click();
        seen+=await area.locator("li").count();
        assert(seen<1000);
      }
      assert.equal(seen,Number((await area.locator("summary").innerText()).match(/\d+/)[0]));
      assert((await area.innerText()).includes(end));
      assert.equal(await page.locator("#foreign").count(),0);
      await back.click();
      assert(await next.isEnabled());
    }
    const [download] =await Promise.all([page.waitForEvent("download"),page.click("#savePcbReport")]);
    const chunks=[];
    for await (const chunk of await download.createReadStream())chunks.push(chunk);
    const report=JSON.parse(Buffer.concat(chunks).toString("utf-8"));
    for(const [kind,count] of Object.entries(report.counts))assert.equal(report.details[kind].length,count);
    assert.equal(report.details.blocked.length,347);
    assert(report.details.pending.some(r=>r.message==="缺口357"+poison));
    assert.equal(report.sources.SENSOR347,"核对"+poison);
    assert.equal(posts.filter(path=>path==="/api/inspect_pcb").length,1);
    assert(!posts.some(path=>["/api/start","/api/preview","/api/plan_design"].includes(path)));
    assert.deepEqual(errors,[]);
    console.log("Long input, mode settings, full paginated PCB results and local JSON export passed.");
  } finally { await browser.close(); }
})().catch(error=>{console.error(error.message);process.exitCode=1;});
