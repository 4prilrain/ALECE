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
// Some library polygons are interpreted as through pads by the router.
// Protect only the opposite copper layer. Preserve the component's own escape layer.
for (const [layer,x,y,w,h] of [...(input.smdBackGuards ?? []), ...(input.slotBackGuards ?? []), ...(input.returnGuards ?? [])]) {
    const poly=eda.pcb_MathPolygon.createPolygon([x-w,y-h,'L',x+w,y-h,x+w,y+h,x-w,y+h,x-w,y-h]);
    const guard=await eda.pcb_PrimitiveRegion.create(layer,poly,[5],undefined,1,false);
    check(guard && guard.getState_RuleType().includes(5),'SMD routing guard failed');
}
for (const [net,layer,x,y,u,v,width] of input.padSpines ?? []) {
    const spine=await eda.pcb_PrimitiveLine.create(net,layer,x,y,u,v,width,false);
    check(spine && spine.getState_Net()===net,'Polygon copper guide failed');
}
const layers = input.copper_layers === undefined ? [1,2] : await studyLayers(input.copper_layers);
const signalPriority = top => (top==='H' ? input.alternateNets : null) ?? input.farSideNets ?? [];
const routeOptions = (top) => ({optimization:2,existingPrimitiveMode:'keep',engineConfig:{
    ...(input.noPadDrills ? {rules:{viaInPadMin:mm(input.noPadDrills),viaPadGap:mm(input.viaPadGapMm ?? 0.15),
        ...(input.viaMm ? {via:{d:mm(input.viaMm.outer),h:mm(input.viaMm.drill)}} : {}),
        ...(input.holeGap ? {holeToHole:mm(input.holeGap)} : {})}} : {}),
    ...(input.supplyNets?.length ? {
        classes:[
            ...(input.narrowSupplies?.length ? [{name:'Connector supply', nets:input.narrowSupplies,
                widths:[16,10,7],priority:31,decouple:true,viaCost:400}] : []),
            {name:'Supply', nets:input.supplyNets, widths:[25,16,10,7], priority:30, decouple:true, viaCost:400},
            ...signalPriority(top).map((n,i)=>({
                name:'Crossing '+i,nets:[n],width:7,priority:28-i
            }))
        ],
        power:{decouple:true}
    } : {}),
    ...(input.pairs?.length ? {
        extraPairs:input.pairs, pairClasses:[{name:'USB',pairs:input.pairs.map(p=>p.name),
            width:7, gap:7, guard:6, layers:[1], viaCost:1000}],
    } : {}),
    layers:layers.map((id,i)=>({id,dir:i%2 ? (top==='V'?'H':'V') : top}))}});
// Keep both passes in the original writer. A changed document, partial result,
// unconfirmed stop or modified primitive disallows the alternate direction.
async function snapshot() {
    check((await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid===identity.pcb,'Changed routing document');
    const sorted = items => items.map(p=>JSON.stringify(p)).sort();
    const components=[];
    for (const c of await PC.getAll()) {
        const pins=await PC.getAllPinsByPrimitiveId(id(c));
        components.push([id(c),ref(c),c.getState_SupplierId(),c.getState_Layer(),
            c.getState_X(),c.getState_Y(),c.getState_Rotation(),sorted(pins.map(measurePad))]);
    }
    check(components.length===input.count,'Incomplete PCB');
    return JSON.stringify([
        sorted(components),sorted(await eda.pcb_PrimitivePad.getAll()),
        sorted(await eda.pcb_PrimitivePolyline.getAll(undefined,11)),
        sorted(await eda.pcb_PrimitiveLine.getAll()),sorted(await eda.pcb_PrimitiveVia.getAll()),
        sorted(await eda.pcb_PrimitiveRegion.getAll()),sorted(await eda.pcb_PrimitivePour.getAll()),
        sorted(await eda.pcb_PrimitivePoured.getAll())
    ]);
}
const before = input.alternateLayers ? await snapshot() : undefined;
const attempts=[];
const started=Date.now();
let route, previous, initialCopper;
const finished=()=>['completed','failed','cancelled','canceled'].includes(route?.state);
try {
    for(const top of input.alternateLayers ? ['V','H'] : ['V']) {
        const passStart=Date.now();
        const options=routeOptions(top);
        const sent=input.recordViaRule ? {...options.engineConfig.rules.via} : null;
        const job=await PD.startAutoRouting(options);
        route=undefined;
        const run={top,cancelRequested:false,signalPriority:input.supplyNets?.length ? signalPriority(top) : []};
        if(sent) run.requestedViaMil=sent;
        if (input.viaPadGapMm !== undefined) {
            const {viaPadGap, viaInPadMin, holeToHole} = options.engineConfig.rules;
            run.requestedGapsMil = {viaPadGap, viaInPadMin, holeToHole};
        }
        if(job?.jobId && previous && job.jobId===previous) {
            // The handle could still refer to the previous run. Do not close the writer.
            return {identity,state:'unknown',attempts};
        }
        if(previous) run.distinctJob=!!job?.jobId;
        if (input.alternateLayers && !job?.aleceRoute) {
            if(!job?.jobId) route={state:'unavailable',partial:true};
            const deadline = started+(input.alternateLayers && top==='V' ? 145000 : 300000);
            while(job?.jobId && Date.now()<deadline){
                await pause(500);
                route=await PD.getAutoJobStatus(job.jobId);
                if(finished()) break;
            }
            if(!finished() && route?.state==='running'){
                run.cancelRequested=true;
                await PD.cancelAutoJob(job.jobId);
                for(let i=0;i<20&&!finished();i++){
                    await pause(500);
                    route=await PD.getAutoJobStatus(job.jobId);
                }
            }
        } else {
            // The visible writer has already waited while retaining control of this job.
            route=await routingResult(PD,job);
        }
        Object.assign(run,{state:route?.state??'unknown', partial:route?.partial??true,
            elapsedMs:Date.now()-passStart});
        if (job?.jobId && finished() && typeof PD.getAutoJobLog==='function') {
            // Only record bounded host diagnostics, never another task's job handle.
            try {
                const trace=await PD.getAutoJobLog(job.jobId);
                const logs=Array.isArray(trace?.logs) ? trace.logs : [];
                run.logCount=logs.length;
                run.logTail=logs.slice(-24).map(item=>String(
                    typeof item==='string' ? item : (item?.message ?? item?.text ?? item?.type ?? '')
                ).replace(/(?:https?:\/\/|[a-z]:[\\/])\S*/gi,'[local]').slice(0,180));
            } catch { run.logAvailable=false; }
        }
        attempts.push(run);
        const cancelled=run.cancelRequested && ['canceled','cancelled'].includes(run.state);
        const exhausted=run.state==='failed' && !run.cancelRequested
            && run.logTail?.at(-1)==='Array buffer allocation failed';
        if(!input.alternateLayers || top!=='V' || run.partial!==false || !(cancelled || exhausted)) break;
        // Only the host's explicit terminal allocation error is recoverable.
        // Never replay transfer, guards or a job with unknown/partial writes.
        if(exhausted) {
            const waitStart=Date.now();
            await pause(16000);
            run.waitMs=Date.now()-waitStart;
            if(run.waitMs<15000) break;
            run.recovery='buffer_allocation';
        } else await pause(1000);
        const end=await PD.getAutoJobStatus(job.jobId);
        run.unchanged = end?.state===run.state && end.partial===false && before===await snapshot();
        if(!run.unchanged || Date.now()-started>180000) break;
        previous=job.jobId;
    }
} catch (error) {
    if (typeof guardDrawing !== 'undefined') throw error;
    // An exception in the job API cannot establish that routing has stopped.
    return {identity,state:'unknown',partial:true,attempts,elapsedMs:Date.now()-started};
}
if(route?.state==='completed'){
    await pause(800);
    check((await PD.save()) === true,'Router save');
    await pause(1000);
    if(!input.alternateLayers && !input.returnBorder && route.partial === false) {
        initialCopper = null;
        try {
            const active = async () => (await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid === identity.pcb;
            if (await active()) {
                const lines = await eda.pcb_PrimitiveLine.getAll();
                const vias = await eda.pcb_PrimitiveVia.getAll();
                if (Array.isArray(lines) && Array.isArray(vias) && await active()) {
                    initialCopper = {lines,vias};
                }
            }
        } catch { /* Absence of the writer observation remains visible. */ }
    }
    if(input.returnBorder && route.partial === false) {
        const pour=eda.pcb_PrimitivePour;
        check(!(await pour.getAll()).length,'Unexpected copper before ground pour');
        const [start,...rest]=input.returnBorder;
        const border=eda.pcb_MathPolygon.createPolygon([...start.map(mm),'L',...rest.flat().map(mm)]);
        check(await pour.create('GND',2,border,'solid',false,'GND',0,6,false),'Bottom ground boundary');
        check((await pour.rebuildAllCopperRegions())?.length===1,'Ground fill missing');
        await pause(1200);
        check((await PD.save())===true,'Ground fill not saved');
        await pause(1000);
        if (input.checkPour) {
            initialCopper = {
                borders: await pour.getAll(), fills: await eda.pcb_PrimitivePoured.getAll(),
                lines: await eda.pcb_PrimitiveLine.getAll(), vias: await eda.pcb_PrimitiveVia.getAll()
            };
        }
    }
}
return {identity,...(input.copper_layers === undefined ? {} : {layers}),state:route?.state??'unknown',partial:route?.partial??true,elapsedMs:Date.now()-started,initialCopper,
    ...(input.alternateLayers ? {attempts} : {})};
