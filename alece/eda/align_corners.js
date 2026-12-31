// One explicitly bounded endpoint edit per primitive, before any ground relief.
// Never repeat an edit on an ambiguous result. All inspection happens by id.
const traces = eda.pcb_PrimitiveLine, pour = eda.pcb_PrimitivePour;
const readTracks = async () => ({
    lines: await traces.getAll(), vias: await eda.pcb_PrimitiveVia.getAll(),
    borders: await pour.getAll()
});
const sortKeys = (_,x) => x && typeof x==='object' && !Array.isArray(x) ?
    Object.fromEntries(Object.keys(x).sort().map(k=>[k,x[k]])) : x;
// Compare the same serialized form that crossed the CLI boundary. Native
// proxies may expose non-JSON members and toJSON hooks before serialization.
const canonical = rows => JSON.parse(JSON.stringify(rows))
    .map(item => JSON.stringify(item, sortKeys)).sort();
let step='open', ordinal=0;
try {
    await openDoc(identity.pcb);
    step='read';
    const previous = await readTracks();
    for (const key of ['lines','vias','borders']) {
        step=key;
        check(previous[key].length===input.before[key].length,'count');
        const a=canonical(previous[key]), b=canonical(input.before[key]);
        check(a.every((value,i)=>value===b[i]),'geometry');
    }
    step='scope';
    const lines = new Map(input.before.lines.map(t=>[t.primitiveId,t]));
    check(lines.size===input.before.lines.length && input.edits.length > 0 &&
        new Set(input.edits.map(e=>e.id)).size===input.edits.length, 'identity');
    for (const edit of input.edits) {
        const t=lines.get(edit.id);
        const keys=Object.keys(edit.set).sort().join(',');
        check(t && t.primitiveLock===false && (keys==='startX,startY' || keys==='endX,endY') &&
            Object.entries(edit.set).every(([k,v])=>Number.isFinite(v) && Math.abs(t[k]-v)<=0.050000001),
            'geometry');
    }
    for (const edit of input.edits) {
        ordinal++;
        const original=lines.get(edit.id);
        const t={...original,...edit.set};
        step='get';
        const current=await traces.get(edit.id);
        check(current && id(current)===edit.id,'identity');
        check(canonical([current])[0]===canonical([original])[0],'geometry');
        step='modify';
        const updated=await traces.modify(edit.id,{...edit.set});
        check(updated && id(updated)===edit.id,'identity');
        step='get';
        const fresh=await traces.get(edit.id);
        check(fresh && id(fresh)===edit.id,'identity');
        step='check';
        check(fresh.getState_Net()===t.net && fresh.getState_Layer()===t.layer &&
            fresh.getState_LineWidth()===t.lineWidth,'properties');
        check(fresh.getState_StartX()===t.startX,'startX');
        check(fresh.getState_StartY()===t.startY,'startY');
        check(fresh.getState_EndX()===t.endX,'endX');
        check(fresh.getState_EndY()===t.endY,'endY');
    }
    step='pour';
    check((await pour.rebuildAllCopperRegions())?.length===1,'count');
    await pause(1200);
    step='save';
    check(await PD.save()===true,'result');
    await pause(1000);
    step='readback';
    const copper=await readTracks();
    copper.fills=await eda.pcb_PrimitivePoured.getAll();
    return {identity,edits:input.edits,copper};
} catch(error) {
    const kind=/timeout|timed out|超时/i.test(String(error)) ? 'timeout' :
        error?.aleceCheck && ['count','geometry','identity','properties','startX',
        'startY','endX','endY','result'].includes(error.message) ? error.message : 'host';
    throw new Error('ALECE_CORNERS['+step+','+kind+','+ordinal+']');
}
