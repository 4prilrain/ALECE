// Only run in a separate session on the new empty PCB, before the first drawing.
const count = input.count;
check([4,6,8].includes(count), 'Unsupported study stack');
await openDoc(identity.pcb);
for (const api of [PC, eda.pcb_PrimitivePolyline, eda.pcb_PrimitiveLine,
                   eda.pcb_PrimitivePad, eda.pcb_PrimitiveVia, eda.pcb_PrimitivePour]) {
    check((await api.getAll()).length === 0, 'Stack requires a new empty board');
}
check(await eda.pcb_Layer.setTheNumberOfCopperLayers(count), 'Copper request rejected');
await pause(700);
check(await PD.save(), 'Stack save failed');
await pause(900);
const enabled = (await eda.pcb_Layer.getAllLayers())
    .filter(l => l.type === 'SIGNAL' && l.layerStatus === 1).map(l => l.id);
return {identity, enabled, stack:await eda.pcb_Layer.getStackup()};
