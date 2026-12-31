// Both author and recipient use actual local files. Never launch a desktop window.
const {chromium} = require("playwright");
const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
const [root, study, archive, hash] = process.argv.slice(2);
const file=n=>path.join(root,n);
(async () => {
  const size={width:1600,height:900}, browser=await chromium.launch({channel:"chrome",headless:true});
  const context=await browser.newContext({viewport:size,...(process.env.ALECE_TEST_RECORD==="1" ?
    {recordVideo:{dir:root,size}} : {})});
  const p=await context.newPage(), errors=[], calls=[], start=Date.now();
  p.setDefaultTimeout(45000);
  p.on("pageerror",e=>errors.push(e.message));
  p.on("request",r=>{
    const u=new URL(r.url());
    if(u.protocol==="data:")return;
    if(u.hostname!=="127.0.0.1")errors.push("external request");
    if(u.pathname.startsWith("/api/"))calls.push(u.pathname.slice(5));
  });
  const snap=async n=>{
    fs.appendFileSync(file("events.jsonl"),JSON.stringify({ms:Date.now()-start,event:n})+"\n");
    if(process.env.ALECE_TEST_RECORD==="1")await p.waitForTimeout(2200);
    await p.screenshot({path:file(n+".png")});
  };
  const act=async (op,selector)=>{
    const request=p.waitForResponse(r=>new URL(r.url()).pathname==="/api/"+op);
    await p.locator(selector).click();
    assert.equal((await request).status(),200,op);
  };
  const result=async (box)=>{
    await box.locator(".open-edit").waitFor();
    const text=await box.innerText();
    const id=text.match(/pcb-edits\/([0-9]{8}-[0-9]{6}-[0-9a-f]{10})\/project/)[1];
    const note=JSON.parse(fs.readFileSync(file("runs/pcb-edits/"+id+"/source.json"),"utf8"));
    assert.equal(note.source.sha256,hash);
    assert.equal(note.order_ready,false);
    assert.equal(note.checked_after_edits,false);
    assert.ok(text.includes(path.basename(note.entry)));
    assert.ok(text.includes("手动修改后"));
    assert.ok(await p.locator("#modal").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    return {id,...note};
  };
  try {
    await p.goto(process.env.DESK_PAGE);
    await p.locator(".start-sheet").waitFor();
    await p.locator('#projects [data-act=open][data-value="'+study+'"]').click();
    await p.locator("#studyPreview").evaluate(img=>img.decode());
    const copy="[data-act=copyPcbProject]";
    assert.equal(await p.locator(copy).count(),1);
    await snap("original");
    await act("copy_pcb_project",copy);
    const first=await result(p.locator("#editCopyResult"));
    await snap("editable");
    await p.setViewportSize({width:320,height:736});
    assert.equal((await result(p.locator("#editCopyResult"))).id,first.id);
    await snap("editable320");
    await p.setViewportSize(size);
    await p.locator("#modal [data-act=close]").click();
    await p.reload();
    await p.locator("#studyPreview").evaluate(img=>img.decode());
    assert.equal(await p.locator(copy).count(),1);
    await p.click("#openPcbReview");
    await p.click("#modal [data-act=receivePcb]");
    assert.equal(await p.locator("#copyReceived").count(),0);
    await p.setInputFiles("#packageZip1",archive);
    await p.fill("#packageHash1",hash);
    await act("inspect_pcb_packages","#verifyPackage");
    await p.locator("#copyReceived").scrollIntoViewIfNeeded();
    assert.ok((await p.locator("#receiveSession").innerText()).includes(hash));
    await snap("record");
    await act("copy_received_pcb","#copyReceived");
    const second=await result(p.locator(".received-copy"));
    assert.notEqual(first.id,second.id);
    await p.locator(".received-copy").scrollIntoViewIfNeeded();
    await snap("received");
    await p.setViewportSize({width:390,height:810});
    assert.equal((await result(p.locator(".received-copy"))).id,second.id);
    await p.fill("#packageHash1","0".repeat(64));
    assert.equal(await p.locator(".received-copy").count(),0);
    assert.equal(calls.filter(c=>c==="copy_pcb_project").length,1);
    assert.equal(calls.filter(c=>c==="copy_received_pcb").length,1);
    assert.ok(!calls.some(c=>/preview|plan_design|reopen_received|start|prepare|rebuild|export|pcb_edit_folder/.test(c)));
    assert.deepEqual(errors,[]);
    fs.writeFileSync(file("copies.json"),JSON.stringify([first,second],null,2),{flag:"wx"});
    console.log("Independent original and recipient copies",first,second.id);
  } catch(e) {
    await snap("failure");
    console.error(e.stack.replace(/https?:\/\/127[.]0[.]0[.]1:\d+\/\S+/g,"[local]"),errors);
    process.exitCode=1;
  } finally {
    fs.writeFileSync(file("ops.json"),JSON.stringify({calls,errors},null,2),{flag:"wx"});
    await context.close();
    await browser.close();
  }
})().catch(e=>{console.error(e.message);process.exitCode=1;});
