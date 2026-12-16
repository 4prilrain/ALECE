const {parts, board_mm = []} = input.design;
const [width, height] = board_mm;
const routed = input.design.module === 'station-core/5';
const prototypeBoard = routed || input.design.module === 'station-core/4';
const layout = prototypeBoard || input.design.module === 'station-core/3';
const rails = layout || input.design.module === 'station-core/2';
const core = rails || input.design.module === 'station-core/1';
const bus = input.design.module === 'i2c-fanout/1';
const chain = input.design.module === 'passive-chain/1';
const circuit = input.design.module === 'alece.circuit/1';
const bank = input.design.module === 'alece.signal-bank/1';
check(bank || circuit || core || bus || chain || input.design.module === 'keys-rc/1', 'Unsupported board family');
await openDoc(identity.page);
check(!(await SC.getAll('part', false)).length && !(await SW.getAll()).length, 'Nonempty sheet');
const lib = await eda.lib_LibrariesList.getSystemLibraryUuid();
check(lib, 'System library not ready');
const devices = {};
for (const {code, mpn, package:pkg, maker, value} of parts) {
    if (devices[code]) continue;
    const found = await eda.lib_Device.searchByProperties({supplierId:code}, lib);
    const matches = found.filter(d => {
        const props = d.otherProperty;
        return d.uuid && props?.['Supplier Part'] === code && props['Manufacturer Part'] === mpn &&
            props['Supplier Footprint'] === pkg && (!bank || ((!maker || props.Manufacturer === maker) &&
            (!value || props.Value === value))) && props.Symbol && props.Footprint;
    });
    check(matches.length === 1, `Expected one exact library match for ${code} / ${mpn}`);
    const {uuid, otherProperty:props} = matches[0];
    devices[code] = {uuid, symbol:props.Symbol, footprint:props.Footprint, mpn, package:pkg};
}
const contacts = {};
for (const p of parts) {
    const c = await SC.create({uuid:devices[p.code].uuid, libraryUuid:lib}, ...p.sch, undefined, p.rotation ?? 0, false, true, true);
    check(c, 'Cannot place ' + p.ref);
    const updated = await SC.modify(id(c), {designator:p.ref});
    check(updated && ref(updated) === p.ref && updated.getState_SupplierId() === p.code, 'Identity: ' + p.ref);
    const pins = await SC.getAllPinsByPrimitiveId(id(updated));
    const seen = new Set();
    for (const pin of pins) {
        const no = String(pin.getState_PinNumber?.() ?? pin.getState_Number());
        const x = pin.getState_X(), y = pin.getState_Y(), a = pin.getState_Rotation();
        check(Object.hasOwn(p.pins, no) && !seen.has(no) && (a === 0 || a === 180 || (rails && p.rotation===90 && (a===90 || a===270))), 'Unsupported pin: '+p.ref+'.'+no);
        if (bank && p.labels) check((pin.getState_PinName?.() ?? pin.getState_Name?.()) === p.labels[no], 'Pin label: '+p.ref+'.'+no);
        seen.add(no);
        if (core && p.pins[no] === null) {
            check(typeof pin.setState_NoConnected === 'function' && typeof pin.done === 'function', 'NC API unavailable: '+Object.getOwnPropertyNames(Object.getPrototypeOf(pin)).filter(n=>/connect|done|nc/i.test(n)).join(','));
            pin.setState_NoConnected(true);
            await pin.done();
            continue;
        }
        contacts[p.ref+'.'+no] = {x, y, a, net:p.pins[no]};
    }
    check(seen.size === Object.keys(p.pins).length, 'Pin count: '+p.ref);
}
// Join the two resistors, shunt switch and filter as an explicit circuit in each row.
const used = new Set();
const wire = async (line, net) => check(await SW.create(line,net), 'Cannot wire '+net);
const text = eda.sch_PrimitiveText;
for (const p of parts.filter(p => !circuit && p.ref.startsWith('SW'))) {
    const i = Number(p.ref.slice(2));
    const ends = [`R${2*i-1}.2`, `R${2*i}.1`, `SW${i}.A`, `R${2*i}.2`, `C${i}.1`];
    const [pull, series, button, out, cap] = ends.map(k => contacts[k]);
    check(pull.net===series.net && series.net===button.net && out.net===cap.net &&
        pull.y===series.y && out.y===cap.y && button.x>pull.x && button.x<series.x, 'Bad row geometry');
    await wire([pull.x,pull.y,series.x,series.y],pull.net);
    await wire([button.x,button.y,button.x-55,button.y],button.net);
    await wire([out.x,out.y,cap.x,cap.y],out.net);
    ends.forEach(k => used.add(k));
    await text.create(75,pull.y-45,`0${i}  /  ${p.label}`,0,'#15576B',undefined,11,true);
}
if (chain) {
    for (const [index, row] of input.design.rows.entries()) {
        const [a,b] = row.pair;
        const left = contacts[a+'.2'], right = contacts[b+'.1'];
        check(left.net === right.net && left.y === right.y && left.x < right.x, 'Invalid passive stage');
        await wire([left.x,left.y,right.x,right.y],left.net);
        used.add(a+'.2'); used.add(b+'.1');
        await text.create(95, left.y+45, '0'+(index+1)+'  /  '+row.label, 0, '#15576B', undefined, 12, true);
        check(await eda.sch_PrimitiveRectangle.create(75,left.y+70,735,130,0,0,'#81A5AE','none',1), 'Stage box');
    }
}
if (rails) {
    for (const {net, anchors, paths, flag} of input.design.sheet.circuits) {
        for (const [key,[x,y]] of Object.entries(anchors)) {
            const pin = contacts[key];
            check(pin && !used.has(key) && pin.net===net && pin.x===x && pin.y===y, 'Pin moved: '+key);
            used.add(key);
        }
        for (const [i,path] of paths.entries()) await wire(path, i===0 && !flag ? net : undefined);
        if (flag) {
            const f = await SC.createNetFlag(net==='GND' ? 'Ground' : 'Power',net,...flag,0,false);
            check(f && f.getState_Net()===net,'Cannot set flag: '+net);
        }
    }
}
// Keep the pull-ups visibly connected to their header, clear of the two supply stubs.
if (core) {
    for (const [r, j] of [['R5.2','J3.3'], ['R6.2','J3.4']]) {
        const a = contacts[r], b = contacts[j];
        const elbow = b.x-90;
        check(a.net===b.net && a.x<elbow && a.a===0 && b.a===180, 'I2C geometry: '+r);
        await wire([a.x,a.y,elbow,a.y,elbow,b.y,b.x,b.y],a.net);
        used.add(r); used.add(j);
    }
}
for (const [key, p] of Object.entries(contacts)) {
    check(used.has(key) || p.a===0 || p.a===180, 'Unrouted vertical pin: '+key);
    const ref = key.split('.')[0];
    const reach = core ? ({J1:105, U1:70, U2:70, J4:60, K1:45}[ref] ?? 55) : 55;
    if (!used.has(key)) await wire([p.x,p.y,p.x+(p.a===0 ? reach : -reach),p.y],p.net);
}
if (core || circuit || bank) {
    for (const {box:[left,bottom,right,top],title} of input.design.sheet.sections) {
        check(await eda.sch_PrimitiveRectangle.create(left,top,right-left,top-bottom,0,0,'#81A5AE','none',1), 'Missing section: '+title);
    }
    for (const [x,y,size,title] of input.design.sheet.texts) {
        check(await text.create(x,y,title,0,size>=13 ? '#15576B':'#446472',undefined,size,size>=13),'Missing text: '+title);
    }
} else if (chain) {
    await text.create(75,775,'ALECE   /   PASSIVE SIGNAL PATH',0,'#15576B',undefined,15,true);
    await text.create(920,620,'J1   /   IN  G  G  OUT',0,'#15576B',undefined,12,true);
} else if (bus) {
    await text.create(75, 775, 'ALECE   /   I2C FANOUT   3V3     PULL-UPS AT HOST', 0, '#15576B', undefined, 15, true);
    for (const p of parts.filter(p => p.ref.startsWith('J'))) {
        await text.create(p.sch[0]-85,p.sch[1]+74,p.ref+'   /   '+p.label,0,'#15576B',undefined,12,true);
    }
} else {
    await text.create(75, 745, 'ALECE   /   CONSOLE INPUT      3V3     ACTIVE LOW', 0, '#15576B', undefined, 15, true);
    await text.create(935, 590, 'HOST   /   J1', 0, '#15576B', undefined, 12, true);
}
await pause(900);
check(await SD.save(), 'Sheet not saved');
await pause(900);
if (core && !layout) return {identity, devices, count:parts.length, wired:Object.keys(contacts).length};
await openDoc(identity.pcb);
check(!(await PC.getAll()).length && !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length, 'Nonempty PCB');
if (layout) {
    check(input.design.scope === 'station_layout' && input.design.copper_layers === 4, 'Unapproved layout');
    check(await eda.pcb_Layer.setTheNumberOfCopperLayers(4), 'Four-layer request rejected');
    await pause(600);
}
await PD.importChanges(identity.sch, true);
await pause(1200);
const components = await PC.getAll();
check(components.length === parts.length, 'Incomplete PCB import: '+components.length);
const polygon = eda.pcb_MathPolygon.createPolygon([0,0,'L',mm(width),0,mm(width),mm(height),0,mm(height),0,0]);
check(await eda.pcb_PrimitivePolyline.create('',11,polygon,6,false), 'No outline');
for (const p of parts) {
    const c = components.find(c => ref(c) === p.ref);
    check(c && c.getState_SupplierId() === p.code, 'Wrong PCB device: ' + p.ref);
    const [x,y,rotation] = p.pcb_mm;
    check(await PC.modify(id(c), {x:mm(x), y:mm(y), rotation}), 'Placement: '+p.ref);
    if (bank && p.label_mm) {
        const attr = eda.pcb_PrimitiveAttribute;
        const labels = await attr.get(await attr.getAllPrimitiveId(id(c)));
        const label = labels.find(a => a.getState_Key() === 'Designator');
        const [lx,ly] = p.label_mm;
        check(label && await attr.modify(id(label), {x:mm(lx),y:mm(ly),rotation:0,fontSize:35,lineWidth:6}), 'Label: '+p.ref);
    }
}
if (layout) {
    if (prototypeBoard) {
        const proto = input.design.prototype;
        const d = mm(proto.npth_mm);
        for (const [number,[x,y]] of Object.entries(proto.mounts_mm)) {
            check(await eda.pcb_PrimitivePad.create(12,number,mm(x),mm(y),0,
                ['ELLIPSE',d,d],'',['ROUND',d],0,0,0,false,0), 'Mount: '+number);
        }
    }
    const attr = eda.pcb_PrimitiveAttribute;
    for (const p of parts) {
        const c = components.find(c => ref(c) === p.ref);
        const attrs = await attr.get(await attr.getAllPrimitiveId(id(c)));
        const label = attrs.find(a => a.getState_Key() === 'Designator');
        const [x,y] = p.label_mm;
        check(label && await attr.modify(id(label), {x:mm(x),y:mm(y),rotation:0,fontSize:35,lineWidth:6}), 'Designator: '+p.ref);
    }
    await pause(800);
    if (routed) await routeStation(input.design.routing);
    check(await PD.save(), 'Placement not saved');
    await pause(950);
    return {identity, devices, count:components.length, scope:'station_layout'};
}
async function routeStation(plan) {
    const pour = eda.pcb_PrimitivePour;
    for (const [net,side,width,x,y,u,v] of plan.lines) {
        check(await eda.pcb_PrimitiveLine.create(net,side,mm(x),mm(y),mm(u),mm(v),width,false), 'Trace: '+net);
    }
    for (const [net,x,y] of plan.vias) {
        check(await eda.pcb_PrimitiveVia.create(net,mm(x),mm(y),...plan.via_mil,0), 'Via: '+net);
    }
    const d = plan.inset_mm;
    const [x,y,w,h] = [d,d,46-d,36-d].map(mm);
    for (const [net,layer] of plan.planes) {
        const poly = eda.pcb_MathPolygon.createPolygon([x,y,'L',w,y,w,h,x,h,x,y]);
        check(await pour.create(net,layer,poly,'solid',false,net,0,6,false),'Pour: '+net);
    }
    const fills = await pour.rebuildAllCopperRegions();
    check(fills?.length === 2, 'Missing power or ground fill');
    await pause(1200);
}

const mark = async (x, y, value, size) => {
    const silk = await eda.pcb_PrimitiveString.create(3,mm(x),mm(y),value,'DEFAULT',size,6,2,0,false,0,false,false);
    check(silk, 'Silk: '+value);
};
for (const key of parts.filter(p => !circuit && p.ref.startsWith('SW'))) {
    await mark(key.pcb_mm[0]-0.39*key.label.length, 4.3, key.label, 39);
}
if (bank) {
    for (const [x,y,label] of input.design.marks) await mark(x,y,label,33);
} else if (circuit) {
    await mark(3,30.5,'ALECE   /   SIGNAL   3V3 MAX',35);
} else if (chain) {
    await mark(3,30.5,'ALECE   /   1:IN   2:3:GND   4:OUT',35);
    for (const [i,row] of input.design.rows.entries()) await mark(20+i*14,7,(i+1)+' '+row.label,36);
} else if (bus) {
    await mark(3, 30.5, 'ALECE   /   1:3V3  2:GND  3:SCL  4:SDA', 35);
    for (const p of parts.filter(p => p.ref.startsWith('J'))) {
        await mark(p.pcb_mm[0]-0.4*p.label.length,p.pcb_mm[1]-5,p.label,39);
    }
} else {
    await mark(3, 29, 'ALECE', 48);
    await mark(width/2-6, 32, '1:3V3  2:GND', 35);
}
await pause(800);
check(await PD.save(), 'PCB not saved');
const job = await PD.startAutoRouting({optimization:2, existingPrimitiveMode:'keep',
    engineConfig:{layers:[{id:1,dir:'V'},{id:2,dir:'H'}],
                  classes:[{name:'POWER',nets:[circuit ? 'V33' : 'VCC_3V3','GND'],width:14,priority:20}]}});
check(job?.jobId, 'Routing did not start');
let route;
for (let i=0; i<65; i++) {
    await pause(500);
    route = await PD.getAutoJobStatus(job.jobId);
    if (['completed','failed','cancelled'].includes(route?.state)) break;
}
check(route?.state === 'completed' && route.partial === false, 'Routing incomplete: '+JSON.stringify(route));
await pause(750);
if (bank) {
    const pour = eda.pcb_PrimitivePour;
    const d = input.design.ground_inset_mm;
    const [x,y,w,h] = [d,d,width-d,height-d].map(mm);
    const polygon = eda.pcb_MathPolygon.createPolygon([x,y,'L',x,h,w,h,w,y,x,y]);
    check(await pour.create('GND',2,polygon,'solid',false,'GND',0,6,false),'Logic ground');
    check((await pour.rebuildAllCopperRegions())?.length===1,'Missing logic ground');
    await pause(1200);
}
check(await PD.save(), 'Routed board not saved');
await pause(950);
return {identity, devices, route, count:components.length, endpoints:Object.keys(contacts).length};
