// Transfer remains editable even if LCEDA can only route a subset of the signals.
await openDoc(identity.pcb);
check((await PC.getAll()).length===input.count && !(await eda.pcb_PrimitiveLine.getAll()).length,'Graph transfer mismatch');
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
