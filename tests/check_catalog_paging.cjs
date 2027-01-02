// Synthetic pages only. No project, real part or network dependency.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
const search = new AsyncFunction("eda","input","setTimeout",
  fs.readFileSync(path.join(__dirname,"../alece/eda/common.js"), "utf8") + "\n" +
  fs.readFileSync(path.join(__dirname,"../alece/eda/lookup.js"), "utf8"));
const query = "SYN1";
const hit = (mpn, id) => ({
  uuid: "device" + id,
  otherProperty: {"Manufacturer Part":mpn, "Supplier Part":"C"+id,
    "Supplier Footprint":"SYN","Manufacturer":"Synthetic","Footprint":"fp","Symbol":"symbol"},
});
const pageOf = (n, start=1) => Array.from({length:n},(_,i)=>hit(query + "-"+(start+i),start+i));
async function read(pages) {
  let read = 0;
  const lookedUp = [];
  const eda = {
    dmt_Project:{
      getCurrentProjectInfo:()=>({name:"catalog",uuid:"project"}),
      waitForReady:id=>id==="project",
    },
    dmt_Board:{getAllBoardsInfo:()=>[{
      uuid:"board",parentProjectUuid:"project",pcb:{uuid:"pcb"},
      schematic:{uuid:"schematic",page:[{uuid:"p"}]}
    }]},
    dmt_EditorControl:{
      openDocument:id=>id==="p" && "tab",
      activateDocument:tab=>assert.equal(tab,"tab"),
      waitForDocumentReady:tab=>tab==="tab",
    },
    dmt_SelectControl:{getCurrentDocumentInfo:()=>({uuid:"p"})},
    lib_LibrariesList:{getSystemLibraryUuid:()=>"lib"},
    lib_Device:{
      search(term, lib, group, type, limit, page) {
        assert.equal(term,query);
        assert.equal(lib,"lib");
        assert.equal(page,++read);
        const data = pages[page-1];
        if (data instanceof Error) throw data;
        return data;
      },
      getByLcscIds([code]) {
        lookedUp.push(code);
        return [hit(query,Number(code.substring(1)))];
      }
    },
    lib_Symbol:{
      get:()=>({uuid:"symbol",libraryUuid:"lib",subPartNames:["main"]}),
      getGeometry:()=>({
        fullBBox:{minX:-40,minY:-60,maxX:30,maxY:50},
        textAnchors:[{key:"Name",x:0,y:0,rotation:0}],
        pins:[{pinNumber:"P.1",pinName:"Signal",x:-40,y:0,rotation:180}]
      })
    },
    lib_Footprint:{getGeometry:()=>({pads:[{padNumber:"P.1"}]})},
  };
  const {rows:[r]} = await search(eda,{name:"catalog",queries:[query]},resolve=>resolve());
  assert.equal(read,pages.length);
  return {r,lookedUp};
}

(async()=>{
  const exact = hit(query,500);
  let {r,lookedUp} = await read([pageOf(25),pageOf(25,26),[exact]]);
  assert.deepEqual(lookedUp,["C500"]);
  assert.equal(r.status,"observed");
  assert.equal(r.options.length,51);
  assert.deepEqual(r.sheet.bounds,[-40,-60,30,50]);
  assert.deepEqual(r.sheet.pins,[[-40,0,180]]);
  assert.deepEqual(r.sheet.anchors,[["Name",0,0,0,"center","middle"]]);
  const first = [exact,...pageOf(24)];
  for (const [pages,status,total] of [
    [[first,[hit(query,501)]],"ambiguous",26],
    [[first,first],"incomplete",25],
    [[first,first.map(d=>({...d,uuid:d.uuid+"-again"}))],"incomplete",25],
    [[first,Array.from({length:25},(_,i)=>({uuid:"bad"+i}))],"incomplete",25],
    [[first,[{otherProperty:{"Manufacturer Part":query}}]],"incomplete",25],
    [[first,undefined],"incomplete",25],
    [[first,new Error("missing receipt")],"incomplete",25],
    [[pageOf(25),pageOf(25,26),[]],"family",50],
    [[pageOf(25),[...pageOf(3,22), ...pageOf(6,26)]],"family",31],
    [[[]],"not_found",0]
  ]) {
    const result=await read(pages);
    assert.equal(result.r.status,status);
    assert.equal(result.r.options.length,total);
    assert.deepEqual(result.lookedUp,[]);
  }
  console.log("Catalogue pagination passed for late, ambiguous, partial, overlapping, empty and stalled pages.");
})().catch(error=>{console.error(error);process.exitCode=1;});
