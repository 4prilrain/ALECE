// Editable design studies: use the host for symbol identities, net transfer and placement.
const {parts, pages, board_mm:[width,height], marks} = input.design;
const retained=input.reuse?.components;
let phase = 'library', partIndex = 0;
// Record elapsed intervals within one editor call. A long import must finish
// before placement. Never race a write against a timer or issue it twice.
const durationsMs = {};
let checkpoint = Date.now();
function elapsed(stage) {
    const now = Date.now();
    durationsMs[stage] = Math.max(0, now - checkpoint);
    checkpoint = now;
}
if (input.blank) {
    check(identity.project!==input.blank.project && ['board','sch','page','pcb'].every(
        k=>identity[k]===input.blank[k]), 'New board identity');
    await openDoc(identity.pcb);
    const stack=await eda.pcb_Layer.getStackup();
    check(stack.unit==='mil' && Math.abs(stack.totalThickness*.0254-input.design.nominal_mm)<.001 &&
        !(await PC.getAll()).length && !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length,
        'New board stack');
}
let readinessReads = 0;
// A headless editor can expose a symbol before its device and footprint are
// usable. Observe the new object by id. Never issue a second create or modify.
async function readySymbol(created, p, renamed) {
    if (!input.design.system) return created;
    const uuid = id(created);
    check(uuid, 'No symbol id');
    let current = created;
    for (let read = 0; read <= 12; read++) {
        if (read) {
            await pause(Math.min(100 * read, 500));
            const matches = (await SC.getAll('part',false)).filter(c=>id(c)===uuid);
            check(matches.length<=1, 'Ambiguous symbol');
            current=matches[0];
            readinessReads++;
        }
        const code=current?.getState_SupplierId();
        check(!code || code===p.code, 'Different supplier');
        if (code===p.code && (!renamed || ref(current)===p.ref)) return current;
    }
    throw new Error('Incomplete symbol');
}
async function verifyGeometry(p, library, geometry) {
    const meta=await geometry.symbol(p.symbol);
    check(meta?.uuid===p.symbol && meta.libraryUuid===library &&
        meta.subPartNames?.length===1 && meta.subPartNames[0], 'Symbol changed');
    const unit=await geometry.unit(p.symbol,meta.subPartNames[0]);
    const fp=await geometry.footprint(p.footprint);
    const labels=new Map((unit?.pins ?? []).map(pin=>[String(pin.pinNumber),String(pin.pinName ?? '')]));
    check(unit?.pins?.length===labels.size && labels.size===Object.keys(p.labels).length &&
        (!unit.subPartName || unit.subPartName===meta.subPartNames[0]) &&
        Object.entries(p.labels).every(([n,label])=>labels.get(n)===label), 'Pin table changed');
    // Compare the observed multiplicity without expanding a claimed pad count.
    const counts = new Map();
    for (const pad of fp?.pads ?? []) {
        const n = String(pad.padNumber ?? '');
        counts.set(n, (counts.get(n) ?? 0) + 1);
    }
    check(counts.size === labels.size && [...labels.keys()].every(
        n => counts.get(n) === (p.pad_counts?.[n] ?? 1)), 'Pad table changed');
    return {code:p.code,pins:labels.size,pads:fp.pads.length};
}
// Import exactly once. A return flag cannot establish which device, logical
// pin or duplicate pad actually reached the board. Inspect all of them before
// drawing an outline or moving a component, including every unconnected pad.
function checkNetlist(netlist) {
    const pending = new Map(parts.map(p=>[p.ref,p]));
    for (const {props,pinInfoMap} of Object.values(netlist.components)) {
        const p=pending.get(props.Designator);
        check(p && pending.delete(p.ref),'Unexpected import reference');
        partIndex=partNumbers.get(p);
        check(props['Supplier Part']===p.code && props['Manufacturer Part']===p.mpn &&
            props['Supplier Footprint']===p.package && (!p.nominal || props.Value===p.nominal) &&
            Object.keys(pinInfoMap).length===Object.keys(p.pins).length &&
            Object.entries(pinInfoMap).every(([number,pin])=>
                Object.hasOwn(p.pins,number) && String(pin.number)===number &&
                (pin.net==='' ? null : pin.net)===p.pins[number]),'Imported netlist mismatch');
    }
    partIndex=0;
    check(!pending.size,'Missing import references '+pending.size);
}
async function checkImportedPads(components, remainingIds) {
    const pending=new Map(parts.map(p=>[p.ref,p]));
    const readback=[];
    for (const c of components) {
        const p=pending.get(ref(c));
        check(p && pending.delete(p.ref) && c.getState_SupplierId()===p.code &&
            (!retained || retained[p.ref]===id(c)),'Imported identity');
        partIndex=partNumbers.get(p);
        const required=new Map(Object.keys(p.pins).map(n=>[n,p.pad_counts?.[n] ?? 1]));
        const pads=[];
        for (const pin of await PC.getAllPinsByPrimitiveId(id(c))) {
            if (remainingIds) check(id(pin).startsWith(id(c)) && remainingIds.delete(id(pin)),
                'Unexpected or duplicate component pad');
            const {number,net}=measurePad(pin);
            const remaining=required.get(number);
            check(remaining>0 && (net==='' ? null : net)===p.pins[number],'Imported pad mismatch');
            if (remaining===1) required.delete(number);
            else required.set(number,remaining-1);
            pads.push([number,net]);
        }
        check(!required.size,'Incomplete footprint');
        readback.push({ref:p.ref,code:p.code,pads});
    }
    partIndex=0;
    check(!pending.size && (!remainingIds || !remainingIds.size),'Missing import footprints or pads');
    return readback;
}
async function attachedGeometry() {
    // getAll() includes the pads and vias inside each footprint. No independent
    // pads or vias may survive the removal of the previous board geometry.
    const pads=(await eda.pcb_PrimitivePad.getAll()).map(id).sort();
    const vias=(await eda.pcb_PrimitiveVia.getAll()).map(id).sort();
    for (const [key, ids] of Object.entries({pads,vias})) {
        const wanted=input.reuse.attached[key];
        check(wanted.length===ids.length && ids.every((v,i)=>v===wanted[i]),
            'Unbound or missing '+key);
    }
    return {pads,vias};
}
try {
check(Array.isArray(pages) && pages.length && Array.isArray(parts) && parts.length, 'Invalid study');
const pageParts = pages.map(() => []);
for (const part of parts) {
    check(Number.isInteger(part.page) && pageParts[part.page], 'Missing sheet for '+part.ref);
    pageParts[part.page].push(part);
}
check(new Set(parts.map(p=>p.ref)).size===parts.length && pageParts.every(group=>group.length), 'Duplicate designator or empty sheet');
const partNumbers = new Map(parts.map((p,i)=>[p,i+1]));
if (!input.design.system) await openDoc(identity.page);
const lib = await eda.lib_LibrariesList.getSystemLibraryUuid();
check(lib,'Library not ready');
if (input.design.panel) check(lib && lib===input.design.library,'Library changed');
const devices = new Map();
const verified = [];
const sheetTiming = [];
const geometry=geometryReader(lib);
const catalog=await devicesByCode(parts.map(p=>p.code),lib);
elapsed('deviceBatch');
for (const p of parts) {
    partIndex=partNumbers.get(p);
    phase='library';
    const hits = catalog.get(p.code);
    const d=hits?.[0], q=d?.otherProperty;
    check(hits?.length===1 && d?.uuid && q?.Symbol && q.Footprint,'Unconfirmed device identity: '+p.code);
    check(q['Supplier Part']===p.code && q['Manufacturer Part']===p.mpn,'Library changed: '+p.code);
    check(q['Supplier Footprint']===p.package,'Library package changed: '+p.code);
    check(!p.nominal || q.Value===p.nominal,'Library nominal changed: '+p.code);
    if (input.design.panel || input.design.system) check(d.uuid===p.device && q.Symbol===p.symbol && q.Footprint===p.footprint && q.Manufacturer===p.maker,'Device changed: '+p.code);
    // The host checks the entire pin table and pad multiplicities for all
    // occurrences of each code before starting this editor session.
    if (devices.has(p.code)) continue;
    if (input.design.system) {
        phase='geometry';
        verified.push(await verifyGeometry(p,lib,geometry));
    }
    // The official create API accepts the complete search hit. Reuse the
    // verified hit for every occurrence, scoped to this invocation only.
    if (input.design.system) check(!d.libraryUuid || d.libraryUuid===lib,'Wrong device library');
    devices.set(p.code,input.design.system && d.libraryUuid===lib ? d : {uuid:d.uuid,libraryUuid:lib});
}
const sheetIds=[];
const keepRouting=input.reuse?.keepRouting===true;
check(!retained || (!keepRouting && Object.keys(retained).length===parts.length &&
    parts.every(p=>Object.hasOwn(retained,p.ref))),'Original components');
elapsed('library');
if (input.reuse) {
    const {source,ids,pages:prior} = input.reuse;
    check(!input.blank && input.design.system && source && source!==identity.project &&
        ['board','sch','page','pcb'].every(k=>ids[k]===identity[k]) &&
        prior.length===pages.length && new Set(prior).size===pages.length &&
        prior[0]===identity.page,'Original schematic identity');
    await openDoc(identity.pcb);
    const stack=await eda.pcb_Layer.getStackup();
    check(stack.unit==='mil' && Math.abs(stack.totalThickness*.0254-input.design.nominal_mm)<.001,'Revision stack');
    if (!keepRouting) {
        check((await PC.getAll()).length===(retained ? parts.length : 0) &&
            !(await eda.pcb_PrimitiveLine.getAll()).length &&
            !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length,'Revision board occupied');
    }
    phase='sheet';
    partIndex=0;
    for (const [k,pageId] of prior.entries()) {
        await openDoc(pageId);
        const pending = new Map(parts.filter(p=>p.page===k).map(p=>[p.ref,p]));
        for (const component of await SC.getAll('part',false)) {
            const p=pending.get(ref(component));
            check(p,'Changed schematic part');
            await readySymbol(component,p,true);
            pending.delete(ref(component));
        }
        check(pending.size===0,'Missing schematic part');
        sheetIds.push(pageId);
    }
} else {
for (const [k,page] of pages.entries()) {
    const started=Date.now(), placements=[];
    phase='sheet';
    partIndex=0;
    const pageId = k===0 ? identity.page : await eda.dmt_Schematic.createSchematicPage(identity.sch);
    check(pageId, 'Page creation failed');
    sheetIds.push(pageId);
    if (k) {
        await pause(1500);
        if (input.design.system) {
            check(await eda.dmt_Project.waitForReady(identity.project,30000),'Page tree not ready');
            const info=await eda.dmt_Schematic.getSchematicPageInfo(pageId);
            check(info?.uuid===pageId && info.parentSchematicUuid===identity.sch,'Unexpected page owner');
        }
    }
    if (input.design.system || k) await openDoc(pageId);
    check(!(await SC.getAll('part',false)).length && !(await SW.getAll()).length,'Sheet occupied');
    const rectangles = eda.sch_PrimitiveRectangle, titles = eda.sch_PrimitiveText;
    if (page.frames.length || page.references?.length) {
        check(!(await rectangles.getAll()).length && !(await titles.getAll()).length,'Sheet already annotated');
    }
    const labels=new Map(), below=new Map();
    for (const p of pageParts[k]) {
        phase='symbol';
        partIndex=partNumbers.get(p);
        const placing=Date.now();
        const c=await SC.create(devices.get(p.code), ...p.sch,undefined,0,false,true,true);
        check(c,'Place '+p.ref);
        await readySymbol(c,p,false);
        phase='identify';
        const renamed=await SC.modify(id(c),{designator:p.ref});
        check(renamed && id(renamed)===id(c),'Changed symbol id');
        const updated=await readySymbol(renamed,p,true);
        check(updated && ref(updated)===p.ref && updated.getState_SupplierId()===p.code,'Wrong component '+p.ref);
        placements.push({ref:p.ref,ms:Math.max(0,Date.now()-placing)});
        phase='wire';
        if (!p.pins) continue; // Library-only component study, no inferred connections.
        const seen=new Set();
        for (const pin of await SC.getAllPinsByPrimitiveId(id(updated))) {
            const no=String(pin.getState_PinNumber?.()??pin.getState_Number());
            check(Object.hasOwn(p.pins,no) && !seen.has(no), 'Pin '+p.ref+'.'+no);
            seen.add(no);
            if(p.labels) check((pin.getState_PinName?.()??pin.getState_Name?.())===p.labels[no], 'Label '+p.ref+'.'+no);
            const net=p.pins[no];
            if(net===null){
                if(input.design.declaredNC || p.confirmedNC?.includes(no)){pin.setState_NoConnected(true);await commitPrimitive(pin,'sch_PrimitivePin');}
                continue;
            }
            const x=pin.getState_X(),y=pin.getState_Y(),a=pin.getState_Rotation();
            const v={0:[1,0],90:[0,1],180:[-1,0],270:[0,-1]}[a];
            const span=input.design.label_version ? p.label_spans[no] : (p.lead_lengths?.[no] ?? 40);
            check(v && Number.isFinite(span) && span>0 && (!input.design.label_version || span>=40), 'Wire geometry '+p.ref+'.'+no);
            const u=x+span*v[0],w=y+span*v[1];
            const stroke=await SW.create([x,y,u,w],net);
            check(stroke,'Wire '+p.ref+'.'+no);
            if(input.design.label_version) {
                phase='wire_id';
                const key=id(stroke);
                check(key && !labels.has(key),'Wire id');
                phase='wire';
                labels.set(key,{net,x:Math.min(x,u)+(v[0]?6:0),y:Math.min(y,w)+(v[1]?6:0)});
                if (v[1]===-1) {
                    const old=below.get(id(updated));
                    below.set(id(updated),{x:p.sch[0]-146,y:Math.min(old?.y??y,y-16)});
                }
            }
        }
        check(seen.size===Object.keys(p.pins).length,'Missing pins '+p.ref);
    }
    if (input.design.label_version) {
        phase='label_read';
        partIndex=0;
        // The live API can expose a translated attribute key. Match the
        // unique visible value by its freshly created WIRE group instead.
        // The saved native NET field is independently checked on reopening.
        const attrs=await eda.sch_PrimitiveAttribute.getAll();
        const found=new Map();
        for (const attr of attrs) {
            const owner=attr.getState_ParentPrimitiveId();
            const wire=labels.get(owner);
            const target=wire ?? below.get(owner);
            if (!target || (wire ? !attr.getState_ValueVisible() : attr.getState_Key()!=='Name')) continue;
            phase='label_style';
            check(!found.has(owner) && attr.getState_ValueVisible() &&
                (!wire || (!attr.getState_KeyVisible() && attr.getState_Value()===target.net)), 'Ambiguous attribute');
            found.set(owner,{attr,target});
        }
        phase='label_missing';
        check(found.size===labels.size+below.size,'Missing attribute');
        phase='label_place';
        for (const {attr,target} of found.values()) {
            attr.setState_X(target.x);
            attr.setState_Y(target.y);
            check(await commitPrimitive(attr,'sch_PrimitiveAttribute'),'Attribute position');
        }
    }
    // LCEDA can discard annotations created before the first symbol on a
    // newly initialized sheet. Draw them last and verify their actual content.
    for (const [x,y,w,h,name] of page.frames) {
        check(await rectangles.create(x,y,w,h,0,0,'#7DADB1','none',1),'Frame');
        check(await titles.create(x+12,y-19,name,0,'#15576B',undefined,11,true),'Frame title');
    }
    for (const [x,y,size,value] of (page.references ?? [])) {
        check(await eda.sch_PrimitiveText.create(x,y,value,0,size>=11?'#15576B':'#446472',undefined,size,size>=11),'Sheet cross-reference');
    }
    const verifySections = async () => {
        if (!page.frames.length && !page.references?.length) return;
        const actualFrames = (await rectangles.getAll()).map(r =>
            [r.getState_TopLeftX(),r.getState_TopLeftY(),r.getState_Width(),r.getState_Height()]);
        const actualTitles = (await titles.getAll()).map(t =>
            [t.getState_X(),t.getState_Y(),t.getState_Content()]);
        const key = rows => JSON.stringify(rows.map(row=>JSON.stringify(row)).sort());
        check(key(actualFrames)===key(page.frames.map(row=>row.slice(0,4))) &&
            key(actualTitles)===key([...page.frames.map(([x,y,,,name])=>[x+12,y-19,name]), ...(page.references ?? []).map(([x,y,,value])=>[x,y,value])]),
            'Sheet annotations differ from preview on page '+(k+1));
    };
    phase='save_sheet';
    partIndex=0;
    await pause(500);
    await verifySections();
    const saving=Date.now();
    check((await SD.save()) === true,'Sheet save');
    const saved=Date.now();
    sheetTiming.push({page:k+1,placements,saveMs:Math.max(0,saved-saving),totalMs:Math.max(0,saved-started)});
    await pause(input.design.system ? 1500 : 700);
    await verifySections();
}
}
phase='import';
let transfer;
elapsed('schematic');
if (input.design.system && !keepRouting) {
    phase='source_nets';
    await settledSheets(sheetIds[sheetIds.length-1]);
    checkNetlist(JSON.parse(await eda.sch_Netlist.getNetlist('JLCEDA')));
    elapsed('sourceNets');
}
phase='import';
await openDoc(identity.pcb);
const layerCount = input.design.copper_layers;
if (layerCount !== undefined) {
    check(!input.design.panel && input.expected, 'Invalid multilayer draft');
    await studyLayers(layerCount);
}
let components;
let attached;
if (keepRouting) {
    // The copied board already contains the reviewed copper. Do not import,
    // update or save it. The host must measure the retained geometry anew.
    components = await PC.getAll();
    const refs = new Map(components.map(c=>[ref(c),c.getState_SupplierId()]));
    check(refs.size===parts.length && refs.size===components.length &&
        parts.every(p=>refs.get(p.ref)===p.code) &&
        (await eda.pcb_PrimitiveLine.getAll()).length>0 &&
        (await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length===1,'Original PCB mismatch');
} else {
if (retained) {
    // A dimension edit does not change the circuit. Measure the original
    // linked components twice and verify the persisted board before moving any.
    phase='existing';
    elapsed('openBoard');
    check(!(await eda.pcb_PrimitiveLine.getAll()).length &&
        !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length &&
        !(await eda.pcb_PrimitiveRegion.getAll()).length &&
        !(await eda.pcb_PrimitivePour.getAll()).length &&
        !(await eda.pcb_PrimitivePoured.getAll()).length,'Existing board geometry');
    attached=await attachedGeometry();
    checkNetlist(JSON.parse(await eda.pcb_Net.getNetlist('JLCEDA')));
    elapsed('existingNets');
    transfer={parts:await checkImportedPads(await PC.getAll(),new Set(attached.pads))};
    await pause(800);
    check((await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid===identity.pcb,'Changed PCB');
    components=await PC.getAll();
    attached=await attachedGeometry();
    transfer.confirmed=await checkImportedPads(components,new Set(attached.pads));
    elapsed('existingPads');
} else {
check(!(await PC.getAll()).length && !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length,'PCB occupied');
elapsed('openBoard');
const acknowledged=await PD.importChanges(identity.sch,true);
elapsed('importChanges');
await pause(1400);
phase='import_check';
components = await PC.getAll();
check(components.length===parts.length,'Imported '+components.length+' expected '+parts.length);
if (input.design.system) {
    const flag = typeof acknowledged === 'boolean' ? acknowledged : typeof acknowledged;
    check(flag===true || flag===false || flag==='undefined','Unexpected import status');
    transfer={flag,parts:await checkImportedPads(components)};
    if (acknowledged!==true) {
        // Some headless imports leave no affirmative return. A second
        // independent read is required. No retries of the import itself.
        await pause(800);
        check((await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid===identity.pcb,'Changed PCB');
        components=await PC.getAll();
        transfer.confirmed=await checkImportedPads(components);
    }
}
elapsed('importReadback');
}
phase='board';
const box=eda.pcb_MathPolygon.createPolygon([0,0,'L',mm(width),0,mm(width),mm(height),0,mm(height),0,0]);
check(await eda.pcb_PrimitivePolyline.create('',11,box,6,false),'Board outline');
for (const p of parts) {
    phase='place';
    partIndex=partNumbers.get(p);
    const c=components.find(c=>ref(c)===p.ref);
    check(c && c.getState_SupplierId()===p.code,'PCB identity '+p.ref);
    const [x,y,rotation]=p.pcb_mm;
    check(await PC.modify(id(c),{x:mm(x),y:mm(y),rotation,...(p.side ? {layer:p.side}: {})}),'Placement '+p.ref);
    if (input.design.silk_version) continue;
    const api=eda.pcb_PrimitiveAttribute;
    const labels=await api.get(await api.getAllPrimitiveId(id(c)));
    const label=labels.find(a=>a.getState_Key()==='Designator');
    if (label) await api.modify(id(label),{x:mm(x-1.5),y:mm(y+p.offset),rotation:0,fontSize:28,lineWidth:5});
}
phase='board';
partIndex=0;
for(const [x,y,title,size] of marks){
    check(await eda.pcb_PrimitiveString.create(3,mm(x),mm(y),title,'DEFAULT',size,6,2,0,false,0,false,false),'Silk');
}
for(const [i,[x,y]] of (input.design.mounts ?? input.mounts ?? [[4,4],[width-4,4],[4,height-4],[width-4,height-4]]).entries()){
    const d=mm(input.design.panel ? 2.5 : 3.2);
    check(await eda.pcb_PrimitivePad.create(12,'H'+(i+1),mm(x),mm(y),0,['ELLIPSE',d,d],'',['ROUND',d],0,0,0,false,0),'Mount');
}
for(const [i,[x,y,d]] of (input.design.guides ?? []).entries()){
    check(await eda.pcb_PrimitivePad.create(12,'H'+(input.design.mounts.length+i+1),mm(x),mm(y),0,['ELLIPSE',mm(d),mm(d)],'',['ROUND',mm(d)],0,0,0,false,0),'Switch guide');
}
elapsed('place');
await pause(700);check((await PD.save()) === true,'Board save');await pause(1000);
elapsed('save');
if (transfer) {
    // The netlist exporter reads the saved PCB. Before save it may still
    // represent the blank sheet even when every live pad has been imported.
    phase='saved_nets';
    checkNetlist(JSON.parse(await eda.pcb_Net.getNetlist('JLCEDA')));
    elapsed('savedNets');
}
}
const result = {identity,sheetIds,count:components.length};
if (layerCount !== undefined) result.layers = await studyLayers(layerCount);
if (transfer) result.transfer=transfer;
if (input.reuse) result.reusedSheets=true;
if (keepRouting) result.keptRouting=true;
if (retained) result.reusedComponents=true;
if (attached) result.reusedGeometry=attached;
if(input.design.system) {
    result.systemLibrary = lib;
    result.libraryReadback = {verified,readinessReads};
    if (!input.reuse) result.sheetTiming=sheetTiming;
}
if (input.design.measure_layout || input.design.panel) {
    const placed = [];
    for (const c of await PC.getAll()) {
        const pins = await PC.getAllPinsByPrimitiveId(id(c));
        placed.push({ref:ref(c), code:c.getState_SupplierId(), side:c.getState_Layer(),
            at:[c.getState_X(), c.getState_Y(), c.getState_Rotation()], geometry:pins.map(measurePad)});
    }
    result.layout = {placed, mounts:measureMounts(await eda.pcb_PrimitivePad.getAll()),
        outline:await eda.pcb_PrimitivePolyline.getAll(undefined,11)};
    if (input.design.system && input.design.nominal_mm !== undefined) {
        const layers = await eda.pcb_Layer.getAllLayers();
        result.layout.enabled = layers.filter(l=>l.type==='SIGNAL' && l.layerStatus===1).map(l=>l.id);
        result.layout.stack = await eda.pcb_Layer.getStackup();
    }
}
elapsed(keepRouting ? 'readOriginal' : 'measure');
if (input.design.system) result.durationsMs=durationsMs;
return result;
} catch (error) {
    // Only this controlled prefix is retained by the host. Preserve timeout
    // semantics so that uncertain writes cannot be replayed or auto-closed.
    throw new Error('ALECE_COMPOSE['+phase+','+partIndex+'] '+String(error));
}
