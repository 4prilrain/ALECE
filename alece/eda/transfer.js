// Import exactly once, only in a byte-checked copy of an approved single-page study.
for (const key of ['board', 'sch', 'page', 'pcb']) {
    check(identity[key] === input.documents[key], 'Wrong copied document: ' + key);
}
await openDoc(identity.page);
const source = JSON.parse(await eda.sch_Netlist.getNetlist('JLCEDA'));
const refs = new Set();
for (const {props, pinInfoMap} of Object.values(source.components)) {
    const name = props.Designator;
    check(Object.hasOwn(input.devices, name) && !refs.has(name), 'Unknown part: ' + name);
    refs.add(name);
    const p = input.devices[name];
    check(props['Supplier Part'] === p.code && props.Footprint === p.footprint &&
        props['Unique ID'] === p.uid && Object.keys(pinInfoMap).length === Object.keys(p.nets).length &&
        Object.entries(pinInfoMap).every(([n, pin]) => p.nets[n] === pin.net), 'Source changed: ' + name);
}
check(refs.size && refs.size === Object.keys(input.devices).length, 'Incomplete schematic');
await openDoc(identity.pcb);
check(!(await PC.getAll()).length && !(await eda.pcb_PrimitivePad.getAll()).length &&
    !(await eda.pcb_PrimitiveLine.getAll()).length && !(await eda.pcb_PrimitiveVia.getAll()).length &&
    !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length, 'Not a blank PCB');
await PD.importChanges(identity.sch, true);
await pause(1300);
const components = await PC.getAll();
for (const c of components) {
    check(refs.delete(ref(c)) && c.getState_SupplierId() === input.devices[ref(c)].code,
        'Unexpected imported part: ' + ref(c));
}
check(!refs.size, 'Incomplete import');
check(await PD.save(), 'PCB not saved');
await pause(950);
return {identity, parts:components.length};
