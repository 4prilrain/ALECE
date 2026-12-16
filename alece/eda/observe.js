await openDoc(identity.page);
await pause(700);
const schematic = JSON.parse(await eda.sch_Netlist.getNetlist('JLCEDA'));
const erc = await eda.sch_Drc.check(true, false, true);
const previews = {};
async function preview(name, generate) {
    if (!input.preview) return;
    try {
        const file = await generate();
        check(file?.size && await eda.sys_FileSystem.saveFileToFileSystem(input.preview + '/' + name, file), 'Not exported');
        previews[name] = file.size;
    } catch (err) { previews[name] = String(err); }
}
await preview('schematic.png', () => eda.sch_ManufactureData.getPngFile('ALECE', (input.schematic_only || input.station_layout) ? {width:3573,height:2538} : undefined));
const extra = {};
if (input.schematic_only || input.station_layout || input.pad_check) {
    const markers = {};
    for (const c of await SC.getAll('part',false)) {
        for (const pin of await SC.getAllPinsByPrimitiveId(id(c))) {
            const key = ref(c)+'.'+String(pin.getState_PinNumber?.() ?? pin.getState_Number());
            check(!Object.hasOwn(markers,key),'Duplicate schematic pin '+key);
            markers[key] = pin.getState_NoConnected();
        }
    }
    const flags=(await SC.getAll('netflag',false)).map(f=>[f.getState_Net(),f.getState_X(),f.getState_Y()]);
    if (input.schematic_only) return {identity,previews,schematic,erc,markers,flags};
    Object.assign(extra,{markers,flags});
}
const pcbTab = await openDoc(identity.pcb);
await pause(750);
const pcb = JSON.parse(await eda.pcb_Net.getNetlist('JLCEDA'));
const placed = [];
// Capture the host measurements once, while the verified PCB is active.
// Keep the compact net pairs used by the original connectivity checks.
extra.pad_geometry_version = 1;
const layers = await eda.pcb_Layer.getAllLayers();
extra.enabled = layers.filter(l => l.type === 'SIGNAL' && l.layerStatus === 1).map(l => l.id);
extra.stack = await eda.pcb_Layer.getStackup();
if (input.station_layout || input.module_map) extra.designators = {};
function measurePad(p) {
    return {number:String(p.getState_PadNumber?.() ?? p.getState_Number()),
        net:p.getState_Net(), x:p.getState_X(), y:p.getState_Y(), layer:p.getState_Layer(),
        shape:p.getState_Pad(), hole:p.getState_Hole(),
        rotation:p.getState_Rotation(), plated:p.getState_Metallization(),
        dx:p.getState_HoleOffsetX?.(), dy:p.getState_HoleOffsetY?.()};
}
for (const c of await PC.getAll()) {
    const pins = await PC.getAllPinsByPrimitiveId(id(c));
    if (input.station_layout || input.module_map) {
        const attr = eda.pcb_PrimitiveAttribute;
        const attrs = await attr.get(await attr.getAllPrimitiveId(id(c)));
        const a = attrs.find(a => a.getState_Key() === 'Designator');
        check(a, 'Missing designator: '+ref(c));
        extra.designators[ref(c)] = [a.getState_Value(),a.getState_X(),a.getState_Y(),a.getState_Rotation(),a.getState_ValueVisible(),a.getState_Layer()];
    }
    const geometry = pins.map(measurePad);
    const part = {ref:ref(c), code:c.getState_SupplierId(),
        at:[c.getState_X(), c.getState_Y(), c.getState_Rotation()]};
    if (input.pad_check) {
        placed.push({...part, id:id(c), side:c.getState_Layer(), pads:geometry});
    } else {
        if (input.station_layout || input.module_map) {
            part.side = c.getState_Layer();
            part.centers = geometry.map(p => [p.number, p.x, p.y]);
        }
        placed.push({...part, pads:geometry.map(p => [p.number, p.net]), geometry});
    }
}
{
    const pads = await eda.pcb_PrimitivePad.getAll();
    extra.pad_count = pads.length;
    extra.mounts = pads.filter(p => /^H[0-9]+$/.test(p.getState_PadNumber())).map(p => ({
        number:p.getState_PadNumber(), layer:p.getState_Layer(), net:p.getState_Net(),
        x:p.getState_X(), y:p.getState_Y(), hole:p.getState_Hole(), pad:p.getState_Pad(),
        plated:p.getState_Metallization(), dx:p.getState_HoleOffsetX(), dy:p.getState_HoleOffsetY()
    }));
}
// Read persisted copper only. Never repair or refill during observation.
const lines = await eda.pcb_PrimitiveLine.getAll();
const vias = await eda.pcb_PrimitiveVia.getAll();
if (input.route_check || input.routed || input.module_map) {
    extra.copper = {lines, vias, borders: await eda.pcb_PrimitivePour.getAll(),
        fills: await eda.pcb_PrimitivePoured.getAll()};
}
if (input.pad_check && input.route_check) extra.drc = await eda.pcb_Drc.checkDetailed();
if (input.placement) {
    extra.outline = await eda.pcb_PrimitivePolyline.getAll(undefined,11);
    await PD.zoomToBoardOutline();
    await pause(450);
    await preview('pcb.png', () => eda.dmt_EditorControl.getCurrentRenderedAreaImage(pcbTab));
}
if (input.pad_check) {
    // No board outline yet. A routing DRC, zoom-to-board or manufacturing export is out of scope.
    const rat = await PD.getRatlines({limit:500});
    return {identity, schematic, pcb, placed, erc, ...extra, ratlines:rat.total,
        traces:lines.length, vias:vias.length,
        outlines:extra.outline?.length ?? (await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length};
}
const drc = await eda.pcb_Drc.checkDetailed();
const rat = await PD.getRatlines({limit:500});
const traces = lines.length;
const outline = await eda.pcb_PrimitivePolyline.getAll(undefined,11);
if (input.routed) {
    const file = await eda.pcb_ManufactureData.getGerberFile('station-review');
    check(file?.size && await eda.sys_FileSystem.saveFileToFileSystem(input.preview + '/review-only.zip',file), 'Gerber export failed');
    extra.gerber_bytes = file.size;
}
await preview('layout.png', async () => {
    await PD.zoomToBoardOutline();
    await pause(650);
    return eda.dmt_EditorControl.getCurrentRenderedAreaImage(pcbTab);
});
return {identity, previews, schematic, pcb, placed, erc, drc, rat, traces, outline, ...extra};
