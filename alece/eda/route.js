// Write a server-computed low-speed routing plan on a verified layout copy only.
for (const key of ['board','sch','page','pcb']) check(identity[key]===input.documents[key], 'Wrong board');
await openDoc(identity.pcb);
await pause(700);
const pour=eda.pcb_PrimitivePour;
check((await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length===1 &&
      !(await eda.pcb_PrimitiveLine.getAll()).length && !(await eda.pcb_PrimitiveVia.getAll()).length &&
      !(await pour.getAll()).length && (await PD.getRatlines({limit:500})).total===input.ratlines,'Unexpected starting copper');
const unit=n=>mm(n/1000);
for (const [net,layer,width,x,y,u,v] of input.plan.lines) {
    check(await eda.pcb_PrimitiveLine.create(net,layer,unit(x),unit(y),unit(u),unit(v),width,false),'Trace '+net);
}
const [start,...rest]=input.plan.plane;
const area=eda.pcb_MathPolygon.createPolygon([...start.map(unit),'L',...rest.flat().map(unit)]);
check(await pour.create('GND',2,area,'solid',false,'GND',0,6,false),'Ground pour');
const filled=await pour.rebuildAllCopperRegions();
check(filled?.length===1,'Missing fill');
await pause(1200);
check(await PD.save(),'Copper not saved');
await pause(950);
return {identity, parts:(await PC.getAll()).length, initialPads:input.pads, count:input.plan.lines.length};
