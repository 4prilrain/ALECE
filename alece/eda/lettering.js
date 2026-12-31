// Only in the original drawing session, once the router has saved the board.
await openDoc(identity.pcb);
const api=eda.pcb_PrimitiveAttribute;
const labels=eda.pcb_PrimitiveString;
const components=await PC.getAll();
const byRef=new Map(components.map(c=>[ref(c),c]));
const pending=new Map();
check(components.length===input.count && byRef.size===input.count &&
    (await labels.getAll()).length===0,'Unexpected board contents');
for(const row of input.items) {
    const component=byRef.get(row.ref);
    check(component && [0,90].includes(row.angle) &&
        Number.isFinite(row.x) && Number.isFinite(row.y),'Invalid target');
    if(row.ref!==row.text) continue;
    const attrs=await api.get(await api.getAllPrimitiveId(id(component)));
    const found=attrs.filter(a=>a.getState_Key()==='Designator');
    check(found.length===1 && found[0].getState_Value()===row.ref &&
        !pending.has(row.ref),'Designator did not match');
    pending.set(row.ref,id(found[0]));
}
check(pending.size===byRef.size,'Incomplete lettering plan');
const written=[];
for (const {ref:name,text,x,y,angle:rotation} of input.items) {
    const primitive=name===text
        ? await api.modify(pending.get(name),{x,y,rotation,layer:3,valueVisible:true,keyVisible:false,
            fontFamily:input.font,fontSize:input.size,lineWidth:input.stroke,alignMode:input.align,mirror:false})
        : await labels.create(3,x,y,text,input.font,input.size,input.stroke,input.align,rotation,false,0,false,false);
    check(primitive,'Lettering write failed');
    written.push(name===text ? pending.get(name) : id(primitive));
}
check(new Set(written).size===input.items.length,'Duplicated lettering');
await pause(500);
check((await PD.save())===true,'PCB lettering not saved');
await pause(1000);
return {identity,items:input.items,written,before:input.before};
