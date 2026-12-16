// Only called for a verified byte copy of a PCB import. No schematic import or routing.
for (const key of ['board','sch','page','pcb']) {
    check(identity[key] === input.documents[key], 'Wrong document: ' + key);
}
await openDoc(identity.pcb);
await pause(750);
const parts = await PC.getAll();
const byRef = new Map(parts.map(c => [ref(c),c]));
const {width,height,boxes,holes} = input.layout;
check(parts.length === byRef.size && parts.length === boxes.length, 'Unexpected parts');
for (const b of boxes) {
    const part = byRef.get(b.ref);
    check(part && part.getState_SupplierId() === b.code && part.getState_Layer() === 1 &&
        part.getState_Rotation() === 0, 'Changed part: ' + b.ref);
}
// PrimitivePad.getAll may include footprint pads. The verified .epcb2 has no free pads.
const initialPads = (await eda.pcb_PrimitivePad.getAll()).length;
let pinCount = 0;
for (const c of parts) pinCount += (await PC.getAllPinsByPrimitiveId(id(c))).length;
check(initialPads === pinCount && !(await eda.pcb_PrimitiveLine.getAll()).length &&
      !(await eda.pcb_PrimitiveVia.getAll()).length && !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length, 'Board already started');
const w = mm(width), h = mm(height);
const polygon = eda.pcb_MathPolygon.createPolygon([0,0,'L',w,0,w,h,0,h,0,0]);
check(await eda.pcb_PrimitivePolyline.create('',11,polygon,6,false), 'No outline');
// Convert top-left micrometres to LCEDA bottom-left mil only at this boundary.
for (const b of boxes) {
    check(await PC.modify(id(byRef.get(b.ref)), {x:mm(b.x/1000), y:mm(height-b.y/1000), rotation:0}), 'Placement: ' + b.ref);
}
for (const hole of holes) {
    const d = mm(hole.drill_um/1000);
    check(await eda.pcb_PrimitivePad.create(12,hole.ref,mm(hole.x/1000),mm(height-hole.y/1000),0,
        ['ELLIPSE',d,d],'',['ROUND',d],0,0,0,false,0), 'Mount: ' + hole.ref);
}
check(await PD.save(),'Layout not saved');
await pause(950);
return {identity, parts:parts.length, initialPads};
