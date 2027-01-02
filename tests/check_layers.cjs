// Synthetic LCEDA interface only. Never launch the editor or load project files.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
const source = name => fs.readFileSync(path.join(__dirname, "../alece/eda", name + ".js"), "utf8");
const step = name => new AsyncFunction("eda", "input", "setTimeout", source("routing") + "\n" + source("common") + "\n" + source(name));
const compose = step("compose"), route = step("graph_route");
const immediate = callback => callback();

function fixture(layers) {
  const state = {requests: [], routes: [], layers: [], active: [], open: "", placed: false};
  layers.forEach((id, i) => {
    if (i) state.layers.push({kind: "dielectric", layerId: 360 + i, thickness: 10, zIndex: i});
    state.layers.push({kind: "copper", layerId: id, thickness: 1, zIndex: i});
    state.active.unshift({type: "SIGNAL", layerStatus: 1, id});
  });
  state.active.push({type: "SIGNAL", layerStatus: 0, id: 35});
  const component = {
    getState_PrimitiveId: () => "item", getState_Designator: () => "U1",
    getState_SupplierId: () => "C101",
  };
  const empty = () => [], ok = () => true;
  const rectangles = [], titles = [];
  const eda = {
    dmt_Project: {getCurrentProjectInfo: () => ({uuid: "project", name: "synthetic"}), waitForReady: ok},
    dmt_Board: {getAllBoardsInfo: () => [{
      uuid: "board", parentProjectUuid: "project", pcb: {uuid: "pcb"},
      schematic: {uuid: "sch", page: [{uuid: "page"}]},
    }]},
    dmt_EditorControl: {openDocument: id => state.open = id, activateDocument: ok, waitForDocumentReady: ok},
    dmt_SelectControl: {getCurrentDocumentInfo: () => ({uuid: state.open})},
    lib_LibrariesList: {getSystemLibraryUuid: () => "library"},
    lib_Device: {getByLcscIds: () => [{uuid: "device", otherProperty: {
      Symbol: "symbol", Footprint: "footprint", "Supplier Part": "C101",
      "Manufacturer Part": "TEST100", "Supplier Footprint": "0603",
    }}]},
    sch_PrimitiveComponent: {getAll: empty, create() { rectangles.length = titles.length = 0; return component; }, modify: () => component, getAllPinsByPrimitiveId: empty},
    sch_PrimitiveWire: {getAll: empty},
    sch_PrimitiveRectangle:{
      create(x,y,w,h){return rectangles.push({getState_TopLeftX:()=>x,getState_TopLeftY:()=>y,getState_Width:()=>w,getState_Height:()=>h});},
      getAll:()=>rectangles,
    },
    sch_PrimitiveText:{
      create(x,y,name){return titles.push({getState_X:()=>x,getState_Y:()=>y,getState_Content:()=>name});},
      getAll:()=>titles,
    },
    sch_Document: {save() {if(state.loseTitle) titles.length=0;return true;}},
    pcb_PrimitiveComponent: {getAll: () => state.placed ? [component] : [], modify: ok},
    pcb_PrimitivePolyline: {getAll: empty, create: ok},
    pcb_PrimitiveLine: {getAll: empty},
    pcb_PrimitivePad: {create: ok},
    pcb_PrimitiveAttribute: {get: empty, getAllPrimitiveId: empty},
    pcb_MathPolygon: {createPolygon: ok},
    pcb_Layer: {
      setTheNumberOfCopperLayers(n) {state.requests.push(n); return true;},
      getAllLayers: () => state.active,
      getStackup: () => ({layers: state.layers}),
    },
    pcb_Document: {
      importChanges() {state.placed = true;},
      startAutoRouting(options) {state.routes.push(options.engineConfig.layers); return {jobId: "test"};},
      getAutoJobStatus: () => ({state: "completed", partial: false}), save: ok,
    },
  };
  return {eda, state};
}

async function checkLayers() {
  for (const count of [2, 4, 6, 8]) {
    // Deliberately give the stack non-consecutive IDs in a different order from getAllLayers().
    const ids = [1, ...[24, 17, 21, 19, 23, 22].slice(0, count - 2), 2];
    const {state, eda} = fixture(ids);
    const options = count === 2 ? {} : {copper_layers: count};
    const design = {
      ...options, board_mm: [40, 25], marks: [], pages: [{frames: [[30,790,235,130,"U1 / C101"]]}],
      parts: [{code: "C101", mpn: "TEST100", ref: "U1", page: 0, package: "0603",
        sch: [50, 50], pcb_mm: [20, 12, 0], pins: {}}],
    };
    const expected = {project: "project", board: "board", pcb: "pcb", sch: "sch", page: "page"};
    const drawing = await compose(eda, {name: "synthetic", design, expected}, immediate);
    assert.deepEqual(state.requests, []);
    const args = {...options, name: "synthetic", expected: drawing.identity, count: drawing.count};
    if (count === 2) {
      const tracks = Array.from({length:100000}, (_,i) => ({primitiveId:"trace"+i}));
      eda.pcb_PrimitiveLine.getAll = () => state.routes.length ? tracks : [];
      eda.pcb_PrimitiveVia = {getAll:()=>[{primitiveId:"newVia"}]};
    }
    const receipt = await route(eda, args, immediate);
    if (count === 2) {
      assert.equal(receipt.initialCopper.lines.at(-1).primitiveId, "trace99999");
      assert.equal(receipt.initialCopper.vias[0].primitiveId, "newVia");
    }
    assert.deepEqual(drawing.layers, count === 2 ? undefined : ids);
    assert.deepEqual(receipt.layers, drawing.layers);
    assert.equal(receipt.state, "completed");
    assert.deepEqual(state.routes, [ids.map((id, i) => ({id, dir: i % 2 ? "H" : "V"}))]);
    const missing=fixture(ids);
    missing.state.loseTitle=true;
    await assert.rejects(compose(missing.eda, {name:"synthetic", design, expected}, immediate),/annotations differ/);
    assert.equal(missing.state.placed,false);
    if (count === 2) continue;
    state.layers[1].thickness = 0;
    await assert.rejects(route(eda, args, immediate), /Copper stack/);
    state.layers[1].thickness = 10;
    state.active.shift();
    await assert.rejects(route(eda, args, immediate), /Copper stack/);
    assert.equal(state.routes.length, 1);
    const broken = fixture([1, 2]);
    await assert.rejects(compose(broken.eda, {name: "synthetic", design, expected}, immediate), /Copper stack/);
    assert.deepEqual(broken.state.routes, []);
  }
  // Cursor pages can be much shorter than the requested maximum.
  const read = new AsyncFunction("eda","input","setTimeout",source("common")+"\nreturn readRatlines();");
  const pages = async getRatlines => {
    const {state,eda}=fixture([1,2]);
    state.open="pcb";
    eda.pcb_Document.getCalculatingRatlineStatus=()=>"active";
    eda.pcb_Document.getRatlines=getRatlines;
    return read(eda,{name:"synthetic"},immediate);
  };
  for (const size of [1,500]) {
    const total = size===1 ? 521 : 100003;
    const result=await pages(({cursor,limit})=>{
      const start=Number(cursor || 0);
      const n=Math.min(size,total-start,limit);
      const hasMore=start+n<total;
      return {items:Array.from({length:n},(_,i)=>({primitiveId:"L"+(start+i)})),total,hasMore,
        nextCursor:hasMore ? String(start+n):undefined};
    });
    assert.equal(result.items.at(-1).primitiveId,"L"+(total-1));
    assert.equal(result.total,total);
  }
  await assert.rejects(pages(()=>({items:[],total:2,hasMore:true,nextCursor:"again"})),/cursor/);
  await assert.rejects(pages(()=>({items:[],total:1,hasMore:false})),/Incomplete/);
  await assert.rejects(pages(()=>({items:[{primitiveId:"x"}],hasMore:true,nextCursor:"again"})),/duplicate/);
  await assert.rejects(pages(({cursor})=>({items:[{primitiveId:cursor??"first"}],hasMore:true,nextCursor:"again"})),/cursor/);
  console.log("Synthetic layer checks passed for 2, 4, 6 and 8 layers with ratline pagination and integrity checks.");
}

checkLayers().catch(error => {console.error(error); process.exitCode = 1;});
