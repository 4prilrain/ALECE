// In-memory document and command stream. No LCEDA session or project files.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const source = ["routing","live"].map(name => fs.readFileSync(path.join(__dirname, "../alece/eda/"+name+".js"), "utf8")).join("\n");
const {withDrawing,waitForRouting,routingResult}=new Function("setTimeout",source+
  "\nreturn {withDrawing,waitForRouting,routingResult};")(f=>f());
const ids = {project:"project",board:"board",pcb:"pcb",sch:"sch",page:"sheet"};
const empty = () => [];

function synthetic(effect) {
  const seen = {writes:[], events:[], reports:[], routing:0, current:null, lines:[], notes:[], selected:[]};
  let reply, handler;
  const board = {uuid:ids.board, pcb:{uuid:ids.pcb}, schematic:{uuid:ids.sch, page:[{uuid:ids.page}]}};
  const events = {
    addMouseEventListener(id,name,fn) { handler=fn; },
    removeEventListener() { handler=null; },
  };
  const host = {
    dmt_Project:{getCurrentProjectInfo: () => ({uuid:ids.project})},
    dmt_Board:{getAllBoardsInfo: () => [board]},
    dmt_EditorControl:{
      openDocument: id => id, activateDocument: id => {seen.current=id;}, waitForDocumentReady: () => true,
    },
    dmt_SelectControl:{getCurrentDocumentInfo: () => ({uuid:seen.current})},
    sch_Event:events, pcb_Event:events,
    pcb_SelectControl:{getAllSelectedPrimitives_PrimitiveId: () => seen.selected},
    pcb_Layer:{
      getStackup: () => ({layers:[{layerId:1,kind:"copper"},{layerId:2,kind:"copper"}]}),
      getAllLayers: () => [1,2].map(id=>({type:"SIGNAL",layerStatus:1,id})),
    },
    sys_FileSystem:{
      readFileFromFileSystem: p => ({text: () => p.endsWith("initial.json") ? "{}" : JSON.stringify(reply)}),
      async saveFileToFileSystem(p,blob) {
        const msg=JSON.parse(await blob.text());
        seen.events.push(msg.event);
        assert(seen.events.length<40,"Drawing cannot wait indefinitely in this synthetic test");
        let decision="go";
        if (msg.label?.startsWith("LCEDA 自动布线") && effect==="route-pause") decision="pause";
        if (msg.label?.startsWith("LCEDA 自动布线") && effect==="lost") decision="stop";
        if (msg.event==="step") {
          if (msg.reason) decision="pause";
          if (effect==="between" && msg.label==="保存 PCB" && !seen.notes.length)
            seen.notes.push({primitiveId:"external",text:"late operator note"});
        } else if (msg.event==="idle") {
          if (effect==="route-pause") assert.equal(seen.routing,3);
          decision="scan";
        }
        else if (msg.event==="report") {
          seen.reports.push(msg);
          decision="stop";
        }
        reply={seq:msg.seq,decision};
        return true;
      },
    },
    pcb_Document:{
      save() {
        seen.writes.push("save");
        if (effect==="during") seen.notes.push({primitiveId:"external",text:"operator note"});
        return true;
      },
      startAutoRouting() {seen.writes.push("route");return effect==="missing-id"?{}:{jobId:"route"};},
      cancelAutoJob(job) {
        seen.writes.push("cancel "+job);
        return true;
      },
      getAutoJobStatus() {
        seen.routing++;
        if (effect==="timeout") return undefined;
        if (effect==="lost" && seen.routing===3) return {state:"canceled"};
        if (seen.routing<3) return {state:"running"};
        seen.lines.push({primitiveId:"route-1",net:"IN"});
        if (effect==="routing-selection") {
          seen.selected.push("route-1");
          handler();
        }
        return {state:"completed"};
      },
    },
    pcb_PrimitiveString:{getAll:()=>seen.notes},
    pcb_PrimitiveLine:{getAll:()=>seen.lines},
  };
  for (const name of ["pcb_PrimitiveComponent","pcb_PrimitivePad","pcb_PrimitiveAttribute",
    "pcb_PrimitivePolyline","pcb_PrimitiveArc","pcb_PrimitiveFill","pcb_PrimitiveVia",
    "pcb_PrimitivePour","pcb_PrimitiveRegion","sch_PrimitiveComponent","sch_PrimitiveAttribute",
    "sch_PrimitiveWire","sch_PrimitiveRectangle","sch_PrimitiveCircle","sch_PrimitivePolygon","sch_PrimitiveText"])
    host[name]={getAll:empty};

  const execute = () => withDrawing(host,{folder:"synthetic",final:false},async (eda,guard)=>{
    await guard.start(ids);
    seen.current=ids.pcb;
    await guard.enter(ids.pcb);
    if (effect==="selection") {
      seen.selected.push("note");
      handler();
    }
    if (effect==="switch") seen.current=ids.page;
    if (["routing","routing-selection","timeout","missing-id","route-pause","lost"].includes(effect)) {
      const job = await eda.pcb_Document.startAutoRouting();
      assert.equal((await routingResult(eda.pcb_Document,job)).state,"completed");
    }
    await eda.pcb_Document.save();
    if (effect==="during") await eda.pcb_Document.save();
  });
  return {execute,seen,clean:()=>assert.equal(handler,null)};
}

(async () => {
  // Unbounded polling is controlled by actual progress, terminal states and
  // cancellation, not an assumed maximum job duration.
  for (const terminal of ["completed","failed","canceled","cancelled"]) {
    let polls=0,progress=0;
    const api={getAutoJobStatus:id=>({jobId:id,state:++polls<8?"queued":polls<180?"running":terminal})};
    assert.equal((await waitForRouting(api,"run",()=>{progress++})).state,terminal);
    assert.equal(polls,180);
    assert.equal(progress,179);
  }
  for (const bad of [undefined,{}, {state:"unknown"}, {state:"completed",jobId:"wrong"},new Error("gone")]) {
    const api={getAutoJobStatus(){if(bad instanceof Error) throw bad;return bad;}};
    await assert.rejects(waitForRouting(api,"run"),/status uncertain/);
  }
  for (const job of [null,undefined,{}, {jobId:0},{jobId:" "}])
    await assert.rejects(routingResult({},job),/status uncertain/);
  let n=0, cancelled=0;
  await assert.rejects(waitForRouting({
    getAutoJobStatus:()=>({state:++n===4?"completed":"running"}),
    cancelAutoJob(){cancelled++;throw new Error("already finished");},
  },"run",()=>{throw new Error("controller unavailable");}),/controller unavailable/);
  assert.equal(n,4);
  assert.equal(cancelled,1);
  for (const effect of ["between","selection","switch","during","routing-selection","timeout","missing-id","routing","route-pause","lost"]) {
    const {execute,seen,clean} = synthetic(effect);
    if (effect==="routing") {
      await execute();
      assert.deepEqual(seen.writes,["route","save"]);
      assert.equal(seen.routing,3);
      assert.equal(seen.events.at(-1),"complete");
    } else if (effect==="lost" || effect==="route-pause") {
      await assert.rejects(execute,/Live control ended/);
      assert.deepEqual(seen.writes,effect==="lost"?["route","cancel route"]:["route"]);
      assert.equal(seen.routing,3);
      assert.equal(seen.reports.length,effect==="lost"?0:1);
      assert(!seen.events.includes("complete"));
    } else if (effect==="timeout" || effect==="missing-id") {
      await assert.rejects(execute,/status uncertain/);
      assert.deepEqual(seen.writes,["route"]);
      assert(!seen.events.includes("complete"));
    } else {
      await assert.rejects(execute,/Live control ended/);
      assert.deepEqual(seen.writes,effect==="during"?["save"]:effect==="routing-selection"?["route"]:[]);
      assert.equal(seen.reports.length,1);
      const report=seen.reports[0];
      assert.equal(report.uncertain,["during","routing-selection"].includes(effect));
      if (["during","between"].includes(effect)) {
        assert.deepEqual(report.before.pcb.text,[]);
        assert.match(report.after.pcb.text[0],/operator note/);
      }
      assert(!seen.events.includes("complete"));
    }
    clean();
  }
  console.log("Live guard passed 10 handoff scenarios plus long jobs, cancellation races and invalid receipts.");
})().catch(error=>{ console.error(error); process.exitCode=1; });
