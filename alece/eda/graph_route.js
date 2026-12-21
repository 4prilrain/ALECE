// Transfer remains editable even if LCEDA can only route a subset of the signals.
await openDoc(identity.pcb);
check((await PC.getAll()).length===input.count && !(await eda.pcb_PrimitiveLine.getAll()).length,'Graph transfer mismatch');
// The host router can miss slot regions inside a footprint. Preserve them as
// explicit no-wire regions; never change the board's clearance or DRC rules.
for(const [x,y,r] of input.exclusions ?? []) {
    const polygon=eda.pcb_MathPolygon.createPolygon([x-r,y-r,'L',x+r,y-r,x+r,y+r,x-r,y+r,x-r,y-r]);
    const region=await eda.pcb_PrimitiveRegion.create(12,polygon,[5],undefined,1,false);
    check(region && region.getState_RuleType().includes(5),'Slot keepout failed');
}
const job=await PD.startAutoRouting({optimization:2,existingPrimitiveMode:'keep',engineConfig:{layers:[{id:1,dir:'V'},{id:2,dir:'H'}]}});
if(!job?.jobId)return {identity,state:'unavailable'};
let route;
for(let i=0;i<85;i++){
    await pause(500);
    route=await PD.getAutoJobStatus(job.jobId);
    if(['completed','failed','cancelled'].includes(route?.state)) break;
}
if(route?.state==='completed'){
    await pause(800);
    check((await PD.save()) === true,'Router save');
    await pause(1000);
}
return {identity,state:route?.state??'unknown',partial:route?.partial??true};
