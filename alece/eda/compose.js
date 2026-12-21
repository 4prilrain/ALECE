// Editable design studies: use the host for symbol identities, net transfer and placement.
const {parts, pages, board_mm:[width,height], marks} = input.design;
check(pages.length>=1 && pages.length<=(input.design.panel ? 7 : 4) && parts.length && parts.length<=180, 'Invalid study');
const lib = await eda.lib_LibrariesList.getSystemLibraryUuid();
if (input.design.panel) check(lib && lib===input.design.library,'Library changed');
const devices = new Map();
for (const p of parts) {
    if (devices.has(p.code)) continue;
    const hits = await eda.lib_Device.getByLcscIds(p.code,lib,true);
    const d=hits?.[0], q=d?.otherProperty;
    check(hits?.length===1 && d?.uuid && q?.Symbol && q.Footprint && q['Supplier Part']===p.code &&
          (!p.nominal || q.Value===p.nominal) && q['Manufacturer Part']===p.mpn && q['Supplier Footprint']===p.package,'Library changed: '+p.code);
    if (input.design.panel) check(d.uuid===p.device && q.Symbol===p.symbol && q.Footprint===p.footprint && q.Manufacturer===p.maker,'Device changed: '+p.code);
    devices.set(p.code,{uuid:d.uuid,libraryUuid:lib});
}
const sheetIds=[];
for (const [k,page] of pages.entries()) {
    const pageId = k===0 ? identity.page : await eda.dmt_Schematic.createSchematicPage(identity.sch);
    check(pageId, 'Page creation failed');
    sheetIds.push(pageId);
    if (k) await pause(1300);
    await openDoc(pageId);
    check(!(await SC.getAll('part',false)).length && !(await SW.getAll()).length,'Sheet occupied');
    for(const [x,y,w,h,name] of page.frames){
        check(await eda.sch_PrimitiveRectangle.create(x,y,w,h,0,0,'#7DADB1','none',1),'Frame');
        await eda.sch_PrimitiveText.create(x+12,y-19,name,0,'#15576B',undefined,11,true);
    }
    for (const p of parts.filter(p=>p.page===k)) {
        const c=await SC.create(devices.get(p.code), ...p.sch,undefined,0,false,true,true);
        check(c,'Place '+p.ref);
        const updated=await SC.modify(id(c),{designator:p.ref});
        check(updated && ref(updated)===p.ref && updated.getState_SupplierId()===p.code,'Wrong component '+p.ref);
        if (!p.pins) continue; // Library-only component study, no inferred connections.
        const seen=new Set();
        for (const pin of await SC.getAllPinsByPrimitiveId(id(updated))) {
            const no=String(pin.getState_PinNumber?.()??pin.getState_Number());
            check(Object.hasOwn(p.pins,no) && !seen.has(no), 'Pin '+p.ref+'.'+no);
            seen.add(no);
            if(p.labels) check((pin.getState_PinName?.()??pin.getState_Name?.())===p.labels[no], 'Label '+p.ref+'.'+no);
            const net=p.pins[no];
            if(net===null){
                if(input.design.declaredNC){pin.setState_NoConnected(true);await pin.done();}
                continue;
            }
            const x=pin.getState_X(),y=pin.getState_Y(),a=pin.getState_Rotation();
            const v={0:[1,0],90:[0,1],180:[-1,0],270:[0,-1]}[a];
            check(v && await SW.create([x,y,x+40*v[0],y+40*v[1]],net),'Wire '+p.ref+'.'+no);
        }
        check(seen.size===Object.keys(p.pins).length,'Missing pins '+p.ref);
    }
    await pause(500);
    check((await SD.save()) === true,'Sheet save');
    await pause(700);
}
await openDoc(identity.pcb);
check(!(await PC.getAll()).length && !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length,'PCB occupied');
await PD.importChanges(identity.sch,true);
await pause(1400);
const components = await PC.getAll();
check(components.length===parts.length,'Imported '+components.length+' expected '+parts.length);
const box=eda.pcb_MathPolygon.createPolygon([0,0,'L',mm(width),0,mm(width),mm(height),0,mm(height),0,0]);
check(await eda.pcb_PrimitivePolyline.create('',11,box,6,false),'Board outline');
for (const p of parts) {
    const c=components.find(c=>ref(c)===p.ref);
    check(c && c.getState_SupplierId()===p.code,'PCB identity '+p.ref);
    const [x,y,rotation]=p.pcb_mm;
    check(await PC.modify(id(c),{x:mm(x),y:mm(y),rotation,...(p.side ? {layer:p.side}: {})}),'Placement '+p.ref);
    const api=eda.pcb_PrimitiveAttribute;
    const labels=await api.get(await api.getAllPrimitiveId(id(c)));
    const label=labels.find(a=>a.getState_Key()==='Designator');
    if (label) await api.modify(id(label),{x:mm(x-1.5),y:mm(y+p.offset),rotation:0,fontSize:28,lineWidth:5});
}
for(const [x,y,title,size] of marks){
    check(await eda.pcb_PrimitiveString.create(3,mm(x),mm(y),title,'DEFAULT',size,6,2,0,false,0,false,false),'Silk');
}
for(const [i,[x,y]] of (input.design.mounts ?? [[4,4],[width-4,4],[4,height-4],[width-4,height-4]]).entries()){
    const d=mm(input.design.panel ? 2.5 : 3.2);
    check(await eda.pcb_PrimitivePad.create(12,'H'+(i+1),mm(x),mm(y),0,['ELLIPSE',d,d],'',['ROUND',d],0,0,0,false,0),'Mount');
}
for(const [i,[x,y,d]] of (input.design.guides ?? []).entries()){
    check(await eda.pcb_PrimitivePad.create(12,'H'+(input.design.mounts.length+i+1),mm(x),mm(y),0,['ELLIPSE',mm(d),mm(d)],'',['ROUND',mm(d)],0,0,0,false,0),'Switch guide');
}
await pause(700);check((await PD.save()) === true,'Board save');await pause(1000);
const result = {identity,sheetIds,count:components.length};
if (input.design.measure_layout || input.design.panel) {
    const placed = [];
    for (const c of await PC.getAll()) {
        const pins = await PC.getAllPinsByPrimitiveId(id(c));
        placed.push({ref:ref(c), code:c.getState_SupplierId(), side:c.getState_Layer(),
            at:[c.getState_X(), c.getState_Y(), c.getState_Rotation()], geometry:pins.map(measurePad)});
    }
    result.layout = {placed, mounts:measureMounts(await eda.pcb_PrimitivePad.getAll()),
        outline:await eda.pcb_PrimitivePolyline.getAll(undefined,11)};
}
return result;
