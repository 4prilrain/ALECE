// Schematic only. Recheck all live identities before placing anything in the new document.
const {parts,sheet,scope,schema}=input.design;
check(scope==='schematic_only' && schema==='alece.active-sheet/1','Wrong schematic scope');
await openDoc(identity.page);
check(!(await SC.getAll('part', false)).length && !(await SW.getAll()).length,'Nonempty sheet');
const lib=await eda.lib_LibrariesList.getSystemLibraryUuid(), devices=new Map();
check(lib,'No system library');
for(const p of parts){
    if(!devices.has(p.code)){
        const rows=await eda.lib_Device.getByLcscIds(p.code,lib,true);
        check(rows?.length===1,'Library: '+p.code);
        devices.set(p.code,rows[0]);
    }
    const d=devices.get(p.code),props=d.otherProperty;
    check(d.uuid && props?.['Supplier Part']===p.code && props['Manufacturer Part']===p.mpn && props['Supplier Footprint']===p.package && props.Symbol && props.Footprint,'Part: '+p.ref);
    if(p.device){
        check(p.device===d.uuid && p.symbol===props.Symbol && p.footprint===props.Footprint && p.maker===props.Manufacturer,'Changed library: '+p.ref);
    }
    if (p.value) check(p.value===props.Value,'Passive: '+p.ref);
}
// The two adjacent parts in a channel share a real wire. Endpoints are
// taken from the actual placed symbols, never estimated from their centers.
const joins = new Map();
for(const [from,to] of input.design.io?.joins ?? []) {
    check(from!==to && !joins.has(from) && !joins.has(to),'Duplicate join');
    joins.set(from,to);
    joins.set(to,from);
}
const pending=new Map();
const paths=[];
for(const p of parts){
    const c=await SC.create({uuid:devices.get(p.code).uuid,libraryUuid:lib},p.sch[0]+(p.symbol_dx??0),p.sch[1],undefined,p.rotation??0,false,true,true);
    check(c,'Placement: '+p.ref);
    const updated=await SC.modify(id(c),{designator:p.ref});
    check(updated && ref(updated)===p.ref && updated.getState_SupplierId()===p.code,'Identity: '+p.ref);
    if(p.name_dx!==undefined){
        const attrs=await eda.sch_PrimitiveAttribute.getAll(id(updated));
        const names=attrs.filter(a=>a.getState_Key()==='Name' && a.getState_ValueVisible());
        check(names.length===1,'Name: '+p.ref);
        names[0].setState_X(p.sch[0]+p.name_dx);
        await commitPrimitive(names[0],'sch_PrimitiveAttribute');
    }
    const pins=await SC.getAllPinsByPrimitiveId(id(updated));
    const seen=new Set();
    for(const pin of pins){
        const n=String(pin.getState_PinNumber?.()??pin.getState_Number());
        const label=pin.getState_PinName?.()??pin.getState_Name?.();
        const x=pin.getState_X(), y=pin.getState_Y(), a=pin.getState_Rotation();
        const reach=p.lead;
        const end=x+(a===0?reach:-reach);
        check(Object.hasOwn(p.pins,n) && !seen.has(n) && (!p.labels || label===p.labels[n]),'Pin: '+p.ref+'.'+n);
        // Exposed ground pad of the optical sensor exits vertically, unlike the bus pins.
        const bottom=p.mpn==='OPT3001DNPR' && n==='7' && p.pins[n]==='GND' && a===270;
        const line=bottom?[x,y,x,y-35]:[x,y,end,y];
        check((bottom || a===0 || a===180) && x%5===0 && y%5===0 &&
              [0,2].every(i=>Math.abs(line[i]-p.sch[0])<=p.extent[0] && Math.abs(line[i+1]-p.sch[1])<=p.extent[1]),'Geometry: '+p.ref+'.'+n);
        seen.add(n);
        if(p.pins[n]===null){pin.setState_NoConnected(true);await commitPrimitive(pin,'sch_PrimitivePin');}
        else if(joins.has(p.ref+'.'+n)){
            const key=p.ref+'.'+n, other=joins.get(key), net=p.pins[n];
            if(!pending.has(other)) pending.set(key,{x,y,a,net});
            else {
                const start=pending.get(other);
                check(start.net===net && start.y===y && start.x<x && start.a===0 && a===180,'Mismatched channel: '+key);
                paths.push([[start.x,y,x,y],net]);
                pending.delete(other);
            }
        }else paths.push([line,p.pins[n]]);
    }
    check(seen.size===Object.keys(p.pins).length,'Incomplete symbol: '+p.ref);
}
check(!pending.size && paths.length===parts.reduce((n,p)=>n+Object.values(p.pins).filter(x=>x!==null).length,0)-joins.size/2,'Incomplete wires');
for(const [line,net] of paths) check(await SW.create(line,net),'Wire: '+net);
for(const {box:[left,bottom,right,top],title} of sheet.sections){
    check(await eda.sch_PrimitiveRectangle.create(left,top,right-left,top-bottom,0,0,'#81A5AE','none',1),'Section: '+title);
}
for(const [x,y,size,title] of sheet.texts){
    check(await eda.sch_PrimitiveText.create(x,y,title,0,size>=12?'#15576B':'#446472',undefined,size,size>=12),'Text: '+title);
}
await pause(900);check(await SD.save(),'Cannot save');await pause(900);
return {identity,parts:parts.length,wires:paths.length};
