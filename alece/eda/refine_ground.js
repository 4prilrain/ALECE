// Only in the original writer, after a completed route. No trace or via edits.
await openDoc(identity.pcb);
const pour = eda.pcb_PrimitivePour;
const original = await pour.getAll();
const regions = eda.pcb_PrimitiveRegion;
const additions = [];
check(original.length === 1 && id(original[0]) === input.border &&
    original[0].getState_Layer() === 2 && original[0].getState_Net() === 'GND',
    'Changed ground boundary');
check(input.centres.length > 0 && input.centres.length <= 6 && input.radius === 0.12,
    'Invalid pour restriction');
for (const [x,y] of input.centres) {
    const d = input.radius;
    const box = eda.pcb_MathPolygon.createPolygon([
        mm(x-d), mm(y-d), 'L', mm(x+d), mm(y-d), mm(x+d), mm(y+d),
        mm(x-d), mm(y+d), mm(x-d), mm(y-d)
    ]);
    // NO_POURS only. The nominal clearance and all routing rules are unchanged.
    const region = await regions.create(2,box,[7],undefined,1,false);
    check(region && region.getState_RuleType().includes(7),'No-pour region missing');
    additions.push(region);
}
check((await pour.rebuildAllCopperRegions())?.length === 1,'Ground fill missing');
await pause(1200);
check((await PD.save()) === true,'Ground fill not saved');
await pause(1000);
return {identity, additions};
