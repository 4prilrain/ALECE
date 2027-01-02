async function readDesignChecks() {
    const result = await readHost(eda.pcb_Drc.checkDetailed({includeGroups:true}));
    check(result?.failedItems === 0 && Array.isArray(result.violations) &&
          result.totalCount === result.violations.length &&
          result.state === (result.totalCount ? 'failed' : 'passed'), 'Incomplete DRC result');
    return result;
}

// Only a rejected host read can qualify for one fresh read session.
// Errors in decoding, assertions, host return shapes or this script are final.
let observeStep = 'page', rejectedRead = false;
async function readHost(promise) {
    try { return await promise; }
    catch (error) {
        rejectedRead = !(error instanceof SyntaxError || error instanceof TypeError ||
            error instanceof ReferenceError || error instanceof RangeError || error?.aleceCheck);
        throw error;
    }
}
try {
await openDoc(identity.page);
if (input.module_map) await settledSheets(identity.page);
else await pause(700);
observeStep = 'schematic';
const schematic = JSON.parse(await readHost(eda.sch_Netlist.getNetlist('JLCEDA')));
observeStep = 'erc';
const erc = await readHost(eda.sch_Drc.check(true, false, true));
const previews = {};
async function preview(name, generate) {
    if (!input.preview) return;
    try {
        const file = await generate();
        check(file?.size && await eda.sys_FileSystem.saveFileToFileSystem(input.preview + '/' + name, file), 'Not exported');
        previews[name] = file.size;
    } catch (err) { previews[name] = String(err); }
}
await preview('schematic.png', () => eda.sch_ManufactureData.getPngFile('ALECE', (input.schematic_only || input.station_layout) ? {width:3573,height:2538} : input.detailSheets ? {width:2382,height:1692} : undefined));
const extra = {};
if (input.verifyMarkers) {
    observeStep = 'markers';
    extra.ncPins = [];
    for (const page of input.verifyMarkers) {
        await openDoc(page);
        for (const c of await readHost(SC.getAll('part',false))) {
            for (const pin of await readHost(SC.getAllPinsByPrimitiveId(id(c)))) {
                if (pin.getState_NoConnected()) {
                    extra.ncPins.push(ref(c)+'.'+String(pin.getState_PinNumber?.() ?? pin.getState_Number()));
                }
            }
        }
    }
}
if (input.schematic_only || input.station_layout || input.pad_check) {
    const markers = {};
    for (const c of await readHost(SC.getAll('part',false))) {
        for (const pin of await readHost(SC.getAllPinsByPrimitiveId(id(c)))) {
            const key = ref(c)+'.'+String(pin.getState_PinNumber?.() ?? pin.getState_Number());
            check(!Object.hasOwn(markers,key),'Duplicate schematic pin '+key);
            markers[key] = pin.getState_NoConnected();
        }
    }
    const flags=(await readHost(SC.getAll('netflag',false))).map(f=>[f.getState_Net(),f.getState_X(),f.getState_Y()]);
    if (input.schematic_only) return {identity,previews,schematic,erc,markers,flags};
    Object.assign(extra,{markers,flags});
}
observeStep = 'board';
const pcbTab = await openDoc(identity.pcb);
if (!input.module_map) await pause(750);
observeStep = 'netlist';
const pcb = JSON.parse(await readHost(eda.pcb_Net.getNetlist('JLCEDA')));
const placed = [];
// Capture the host measurements once, while the verified PCB is active.
// Keep the compact net pairs used by the original connectivity checks.
extra.pad_geometry_version = 1;
if (input.testLegend) {
    // Only return the number of matching test legends, never unrelated board text.
    const labels = await eda.pcb_PrimitiveString.getAll();
    extra.testLegendCount = labels.filter(s => s.getState_Layer() === 3 &&
        s.getState_Text() === input.testLegend).length;
}
observeStep = 'layers';
const layers = await readHost(eda.pcb_Layer.getAllLayers());
extra.enabled = layers.filter(l => l.type === 'SIGNAL' && l.layerStatus === 1).map(l => l.id);
extra.stack = await readHost(eda.pcb_Layer.getStackup());
if (input.station_layout || input.module_map) extra.designators = {};
if (input.lettering) {
    extra.lettering = {attributes:[], strings:await readHost(eda.pcb_PrimitiveString.getAll())};
}
observeStep = 'parts';
for (const c of await readHost(PC.getAll())) {
    const pins = await readHost(PC.getAllPinsByPrimitiveId(id(c)));
    if (input.station_layout || input.module_map) {
        const attr = eda.pcb_PrimitiveAttribute;
        const attrs = await readHost(attr.get(await readHost(attr.getAllPrimitiveId(id(c)))));
        const a = attrs.find(a => a.getState_Key() === 'Designator');
        check(a, 'Missing designator: '+ref(c));
        if (input.lettering) {
            check(attrs.filter(v=>v.getState_Key()==='Designator').length===1,'Duplicate designator');
            extra.lettering.attributes.push(a);
        }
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
    const pads = await readHost(eda.pcb_PrimitivePad.getAll());
    extra.pad_count = pads.length;
    extra.mounts = measureMounts(pads);
}
// Read persisted copper only. Never repair or refill during observation.
observeStep = 'copper';
const lines = await readHost(eda.pcb_PrimitiveLine.getAll());
const vias = await readHost(eda.pcb_PrimitiveVia.getAll());
if (input.route_check || input.routed || input.module_map) {
    extra.copper = {lines, vias, borders: await readHost(eda.pcb_PrimitivePour.getAll()),
        fills: await readHost(eda.pcb_PrimitivePoured.getAll())};
    if (input.checkPour) {
        const regions = await readHost(eda.pcb_PrimitiveRegion.getAll());
        extra.copper.restrictions = regions.filter(r => r.getState_RuleType().includes(7));
        if (input.checkTrackGuards) {
            extra.copper.trackGuards = regions.filter(r => r.getState_RuleType().includes(5));
        }
    }
}
if (input.pad_check && input.route_check) extra.drc = await readDesignChecks();
if (input.placement) {
    extra.outline = await readHost(eda.pcb_PrimitivePolyline.getAll(undefined,11));
    await PD.zoomToBoardOutline();
    await pause(450);
    await preview('pcb.png', () => eda.dmt_EditorControl.getCurrentRenderedAreaImage(pcbTab));
}
if (input.pad_check) {
    // No board outline yet. A routing DRC, zoom-to-board or manufacturing export is out of scope.
    const rat = await readRatlines();
    return {identity, schematic, pcb, placed, erc, ...extra, ratlines:rat.total,
        traces:lines.length, vias:vias.length,
        outlines:extra.outline?.length ?? (await readHost(eda.pcb_PrimitivePolyline.getAll(undefined,11))).length};
}
observeStep = 'drc';
const drc = await readDesignChecks();
observeStep = 'ratlines';
const rat = await readRatlines();
extra.ratlineStatus = 'active';
const traces = lines.length;
const outline = await readHost(eda.pcb_PrimitivePolyline.getAll(undefined,11));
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
} catch (error) {
    const kind = rejectedRead ? 'host' : 'check';
    throw new Error('ALECE_OBSERVE['+observeStep+','+kind+'] '+String(error));
}
