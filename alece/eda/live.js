// Runs only inside a newly opened, visible CLI writer. No user-authored JS.
// Each permission applies to one operation. A missing reply can never mean "go".
async function withDrawing(host, {folder:dir,final}, run) {
    const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
    const files = host.sys_FileSystem;
    const read = async name => JSON.parse(await (await files.readFileFromFileSystem(dir+'/'+name)).text());
    const docs = await read('initial.json');
    let seq = 0, selected = false, uncertain = false;
    let identity, current, pages, label, routing = false, saved = false;
    let sheetChanged = false;
    const placed = new Set(), listeners = [];
    const key = x => x.getState_PrimitiveId();
    const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
    const sameRotation = (a,b) => {
        if (!Number.isFinite(a) || !Number.isFinite(b)) return false;
        const delta = Math.abs((a % 360 - b % 360) % 360);
        return Math.min(delta,360-delta) <= Number.EPSILON * 360;
    };
    const require = (ok, why) => {if (!ok) throw new Error(why);};
    const active = async () => (await host.dmt_SelectControl.getCurrentDocumentInfo())?.uuid;
    const hud = async (event, data = {}) => {
        const blob = new Blob([JSON.stringify({seq:++seq,event,...data})], {type:'application/json'});
        require(await files.saveFileToFileSystem(dir+'/request.json',blob),'Live status unavailable');
        const until = Date.now()+10000;
        do {
            await sleep(45);
            const response = await read('reply.json');
            if (response.seq !== seq) continue;
            require(['go','wait','scan','pause'].includes(response.decision),'Live control ended');
            return response.decision;
        } while (Date.now()<until);
        throw new Error('No live controller');
    };
    const components = async pcb => {
        const api = pcb ? host.pcb_PrimitiveComponent : host.sch_PrimitiveComponent;
        const items = pcb ? await api.getAll() : await api.getAll('part', false);
        const parts = Object.create(null), pins = [];
        for (const c of items) {
            const id = key(c);
            require(id && !parts[id], 'Unexpected component identity');
            parts[id] = {ref:c.getState_Designator(), code:c.getState_SupplierId(),
                device:c.getState_Device?.(), footprint:c.getState_Footprint?.(),
                value:c.getState_Value?.(), layer:c.getState_Layer?.(),
                locked:c.getState_PrimitiveLock?.() ?? c.getState_Lock?.(), mirror:c.getState_Mirror?.(),
                at:[c.getState_X(),c.getState_Y(),c.getState_Rotation()]};
            for (const pin of await api.getAllPinsByPrimitiveId(id)) {
                if (pcb) {
                    pins.push([key(pin),id,String(pin.getState_PadNumber?.() ?? pin.getState_Number()),
                        pin.getState_Net(),pin.getState_Layer(),pin.getState_Pad(),pin.getState_Hole(),
                        pin.getState_Metallization?.(),pin.getState_HoleOffsetX?.(),pin.getState_HoleOffsetY?.()]);
                } else {
                    pins.push([id,String(pin.getState_PinNumber?.() ?? pin.getState_Number()),
                        pin.getState_PinName?.(),pin.getState_NoConnected()]);
                }
            }
        }
        pins.sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
        const attributes = Object.create(null);
        const attr = pcb ? host.pcb_PrimitiveAttribute : host.sch_PrimitiveAttribute;
        for (const row of await attr.getAll()) {
            const parent = row.getState_ParentPrimitiveId();
            if (!Object.hasOwn(parts,parent)) continue;
            const id = key(row);
            require(id && !attributes[id], 'Unexpected attribute identity');
            attributes[id] = {parent,name:row.getState_Key(),value:row.getState_Value(),
                at:[row.getState_X(),row.getState_Y(),row.getState_Rotation()],
                visible:[row.getState_KeyVisible(),row.getState_ValueVisible()],
                layer:row.getState_Layer?.(),size:row.getState_FontSize?.(),
                width:row.getState_LineWidth?.(),locked:row.getState_PrimitiveLock?.()};
        }
        return {parts, pins, attributes:Object.fromEntries(Object.entries(attributes).sort(([a],[b])=>a.localeCompare(b)))};
    };
    const values = async (api,...args) => {
        const rows = await api.getAll(...args);
        require(Array.isArray(rows), 'No primitive readback');
        return rows.map(v => JSON.stringify(v)).sort();
    };
    async function snapshot(uuid) {
        require(await active() === uuid, 'Active document changed');
        const pcb = uuid === identity.pcb;
        const result = {title:pcb?'PCB':'原理图 '+(pages.indexOf(uuid)+1),...await components(pcb)};
        if (pcb) {
            const ownedPads = new Set(result.pins.map(pin=>pin[0]));
            const pads = await host.pcb_PrimitivePad.getAll();
            Object.assign(result, {
                outline:await values(host.pcb_PrimitivePolyline),
                holes:pads.filter(p=>!ownedPads.has(key(p))).map(p=>JSON.stringify(p)).sort(),
                tracks:await values(host.pcb_PrimitiveLine),
                arcs:await values(host.pcb_PrimitiveArc),
                fills:await values(host.pcb_PrimitiveFill),
                vias:await values(host.pcb_PrimitiveVia),
                pours:await values(host.pcb_PrimitivePour),
                text:await values(host.pcb_PrimitiveString),
                regions:await values(host.pcb_PrimitiveRegion),
                stack:[(await host.pcb_Layer.getAllLayers()).filter(l=>l.type==='SIGNAL'&&l.layerStatus===1).map(l=>l.id).sort(),
                    (await host.pcb_Layer.getStackup()).layers.map(l=>[l.layerId,l.kind,l.thickness,l.material,l.permittivity,l.zIndex])]
            });
        } else {
            Object.assign(result, {
                wires:await values(host.sch_PrimitiveWire),
                flags:await values(host.sch_PrimitiveComponent,'netflag',false),
                shapes:await values(host.sch_PrimitiveRectangle),
                circles:await values(host.sch_PrimitiveCircle),
                polygons:await values(host.sch_PrimitivePolygon),
                text:await values(host.sch_PrimitiveText)
            });
        }
        require(await active() === uuid, 'View changed during readback');
        return JSON.parse(JSON.stringify(result));
    }
    async function show(uuid) {
        const editor = host.dmt_EditorControl;
        const tab = await editor.openDocument(uuid);
        require(tab, 'Document unavailable');
        await editor.activateDocument(tab);
        await editor.waitForDocumentReady(tab,15000);
        await sleep(230);
        require(await active() === uuid, 'Unexpected document');
    }
    async function tree() {
        const p = await host.dmt_Project.getCurrentProjectInfo();
        const boards = await host.dmt_Board.getAllBoardsInfo();
        const b = boards?.[0];
        require(p?.uuid === identity.project && boards.length===1 && b.uuid===identity.board &&
                b.schematic?.uuid===identity.sch && b.pcb?.uuid===identity.pcb, 'Different project');
        const ids = b.schematic.page.map(page => page.uuid);
        require(ids.length && ids.every(Boolean) && new Set(ids).size===ids.length &&
                !ids.includes(identity.pcb), 'Invalid page tree');
        return ids;
    }
    async function scan() {
        const now = await tree();
        const result = {};
        if (!same([...now].sort(),[...pages].sort())) uncertain = true;
        for (const uuid of [...Object.keys(docs).filter(id=>id!==current),current]) {
            if (!(uuid===identity.pcb || now.includes(uuid))) continue;
            if (await active() !== uuid) await show(uuid);
            result[uuid] = await snapshot(uuid);
        }
        return result;
    }
    async function importedIds() {
        // LCEDA assigns hidden schematic "Unique ID" values on first PCB import.
        // Only adopt this initial back-annotation, never a later ID edit.
        for (const uuid of pages) {
            const doc = docs[uuid];
            if (!doc) continue;
            await show(uuid);
            const actual = await snapshot(uuid);
            const {attributes} = actual;
            for (const [id,row] of Object.entries(attributes)) {
                const old = doc.attributes[id];
                if (row.name!=='Unique ID' || !/^gge[1-9][0-9]*$/.test(row.value) ||
                    row.visible.some(Boolean) || !Object.hasOwn(doc.parts,row.parent) ||
                    (old && (old.name!==row.name || old.parent!==row.parent || old.value))) continue;
                doc.attributes[id] = old ? {...old,value:row.value} : row;
            }
            doc.attributes = Object.fromEntries(Object.entries(doc.attributes).sort(([a],[b])=>a.localeCompare(b)));
            if (!same(doc,actual)) sheetChanged = true;
        }
        await show(current);
    }
    async function handoff() {
        while (true) {
            const instruction = await hud('idle');
            if (instruction==='scan') {
                selected = false;
                const after = await scan();
                // Activating a document can itself emit an empty selection event.
                selected = false;
                const action = await hud('report',{before:docs,after,uncertain,
                    placed:saved||routing ? [] : [...placed]});
                if (action==='go') {
                    Object.assign(docs,after);
                    sheetChanged = false;
                    return;
                }
            } else require(instruction==='wait','Unexpected live control');
            await sleep(200);
        }
    }
    async function boundary(title) {
        label = title;
        while (true) {
            let reason = '';
            if (uncertain) reason='绘制与编辑重叠或文档结构变化，已暂停绘图。';
            else if (sheetChanged) reason='检测到其他图页的改动，已暂停绘图。';
            else if (await active() !== current) reason='检测到切换文档，已暂停绘图。';
            else {
                if (selected) {
                    selected = false;
                    const api = current===identity.pcb ? host.pcb_SelectControl : host.sch_SelectControl;
                    if ((await api.getAllSelectedPrimitives_PrimitiveId()).length)
                        reason='检测到画布选择，已暂停绘图。';
                }
                if (!same(docs[current],await snapshot(current))) reason='检测到手动编辑，已暂停绘图。';
            }
            const action = await hud('step',{label,reason});
            if (action==='pause') await handoff();
            else {
                require(action==='go' && !reason,'Live write not authorized');
                // A click or a complete edit can land while waiting for permission.
                if (!selected && await active()===current &&
                    same(docs[current],await snapshot(current)) && !selected) return;
            }
        }
    }
    const controls = {
        async start(ids) {
            identity = ids;
            pages = await tree();
            const prior = Object.keys(docs);
            if (prior.length && !same(prior.sort(),[identity.pcb,...pages].sort())) uncertain = true;
            // Include unvisited documents so edits on a different tab are seen.
            for (const uuid of [identity.pcb,...pages]) {
                await show(uuid);
                const actual = await snapshot(uuid);
                if (Object.hasOwn(docs,uuid)) {
                    if (!same(docs[uuid],actual)) sheetChanged = true;
                } else if (!prior.length) docs[uuid] = actual;
            }
            current = await active();
            require(uncertain || Object.hasOwn(docs,current),'Unexpected initial document');
            for (const api of [host.sch_Event,host.pcb_Event]) {
                const id = 'alece-selection-'+Math.random().toString(36).slice(2);
                try {
                    api.addMouseEventListener(id,'selected',()=>{selected=true;},false);
                    listeners.push([api,id]);
                } catch { /* Some standalone hosts only support readback polling. */ }
            }
            await boundary('核对当前工程和画布');
        },
        async enter(uuid) {
            current = uuid;
            if (!Object.hasOwn(docs,uuid)) {
                pages = await tree();
                require(pages.includes(uuid),'Unknown new page');
                docs[uuid] = await snapshot(uuid);
            }
            await boundary(docs[uuid].title+' · 准备绘制');
        },
        boundary,
        commit(row,area) {
            return mutate(area,'done',row,[]);
        },
        async finish() {
            await boundary('核对本阶段绘制结果');
            if (!final) {
                while (await hud('complete',{documents:docs})==='pause') await handoff();
                return;
            }
            // LCEDA cannot independently reopen an open project at its original
            // path. Check every sheet once more after the operator elects to close.
            while (true) {
                const action = await hud('ready');
                if (action==='pause') await handoff();
                else if (action==='scan') {
                    const after = await scan();
                    if (await hud('report',{before:docs,after,uncertain,placed:[]})==='go') break;
                    await handoff();
                } else require(action==='wait','Unexpected drawing state');
                await sleep(200);
            }
        }
    };
    const topics = {
        sch_PrimitiveComponent:'原理图器件', sch_PrimitiveWire:'原理图导线',
        sch_PrimitiveText:'原理图标注', sch_PrimitiveRectangle:'原理图分区',
        pcb_PrimitivePolyline:'板框', pcb_PrimitiveComponent:'封装', pcb_PrimitiveAttribute:'位号',
        pcb_PrimitiveLine:'走线', pcb_PrimitiveVia:'过孔', pcb_PrimitiveString:'丝印',
        pcb_PrimitivePad:'焊盘和安装孔', pcb_PrimitivePour:'覆铜', pcb_PrimitiveRegion:'禁布区',
    };
    const operations = {
        create:'绘制',modify:'调整',done:'更新引脚或属性',createNetFlag:'添加网络标识',save:'保存',
        importChanges:'从原理图导入 PCB',startAutoRouting:'启动 LCEDA 自动布线',
        createSchematicPage:'添加原理图页',rebuildAllCopperRegions:'重建铜区',
        setTheNumberOfCopperLayers:'设置铜层',
    };
    function describe(area, method, args) {
        let ref = '';
        if (method==='modify') ref = args[1]?.designator ?? docs[current]?.parts[args[0]]?.ref ?? '';
        if (area==='sch_PrimitiveWire') ref = args[1] || '';
        return [operations[method],topics[area] || (method==='save'?docs[current]?.title:''),ref].filter(Boolean).join(' ');
    }
    function detectOverlap(area, method, args, result, before, after) {
        // A drawing call can only claim its own drawing group. In particular a
        // save must never absorb an edit to a different component or network.
        const groups = {
            sch_PrimitiveComponent:['parts','pins','attributes'], sch_PrimitiveWire:['wires'],
            sch_PrimitivePin:['pins'], sch_PrimitiveAttribute:['attributes'], pcb_PrimitiveAttribute:['attributes'],
            sch_PrimitiveText:['text'],sch_PrimitiveRectangle:['shapes'],
            pcb_PrimitivePolyline:['outline'],pcb_PrimitiveComponent:['parts','pins','attributes'],
            pcb_PrimitiveLine:['tracks'],pcb_PrimitiveVia:['vias'],pcb_PrimitiveString:['text'],
            pcb_PrimitivePad:['holes'],pcb_PrimitivePour:['pours'],pcb_PrimitiveRegion:['regions'],
            pcb_Layer:['stack']
        };
        const own = method==='importChanges' ? ['parts','pins','attributes'] :
            method==='createNetFlag' ? ['flags'] :
            method==='startAutoRouting' ? ['tracks','vias','arcs'] : (groups[area] || []);
        const expected = {...before};
        for (const group of own) {
            const id = method==='modify' ? args[0] : result?.getState_PrimitiveId?.();
            if (group==='parts' && method!=='importChanges') {
                if (id && after.parts[id]) {
                    let part = after.parts[id];
                    if (method==='modify' && before.parts[id]) {
                        const old = before.parts[id], edit = args[1];
                        if (area==='pcb_PrimitiveComponent') {
                            if (Math.abs(edit.x-part.at[0])>.01 || Math.abs(edit.y-part.at[1])>.01 ||
                                !sameRotation(edit.rotation,part.at[2])) continue;
                            part = {...old,at:part.at,layer:edit.layer ?? old.layer};
                        } else part = {...old,ref:edit.designator};
                    }
                    expected.parts = {...before.parts,[id]:part};
                }
            } else if (group==='attributes' && method!=='importChanges') {
                const entries = Object.entries(after.attributes);
                const own = ([attr,item]) => area.endsWith('Attribute') ? attr===id : item.parent===id;
                expected.attributes = Object.fromEntries(
                    [...Object.entries(before.attributes).filter(pair=>!own(pair)),...entries.filter(own)]
                        .sort(([a],[b])=>a.localeCompare(b)));
            } else if (group==='pins' && method==='modify') {
                // Placement may move pads but must not change their nets or shape.
                expected.pins = before.pins;
            } else if (group==='pins' && method==='done' && area==='sch_PrimitivePin') {
                // The only pin mutation in the bundled scripts is setting NC.
                const number = String(result.getState_PinNumber?.() ?? result.getState_Number());
                const changed = after.pins.filter(pin=>!before.pins.some(old=>same(old,pin)));
                if (changed.length===1 && changed[0][1]===number && changed[0][3]===true) {
                    const pin = changed[0];
                    expected.pins = before.pins.map(old=>same(old.slice(0,3),pin.slice(0,3)) ? pin : old)
                        .sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
                }
            } else if (method==='create' && group==='pins') {
                expected.pins = [...before.pins,...after.pins.filter(pin=>pin[0]===id)]
                    .sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
            } else if ((method==='create' || method==='createNetFlag') && group in after) {
                // An unrelated insertion/deletion in the same group must stay visible.
                const ids = new Set((Array.isArray(result)?result:[result]).map(x=>x?.getState_PrimitiveId?.()).filter(Boolean));
                const belongs = raw => {
                    const item = JSON.parse(raw);
                    return ids.has(item.primitiveId) || (group==='wires' && item.net===args[1]);
                };
                const added = after[group].filter(raw=>!before[group].includes(raw));
                const removed = before[group].filter(raw=>!after[group].includes(raw));
                if (added.length===1 && !removed.length && (!ids.size || belongs(added[0]))) {
                    expected[group] = after[group];
                } else if (group==='wires' && added.length===1 && added.every(belongs) && removed.every(belongs)) {
                    expected[group] = after[group];
                } else if (ids.size) {
                    expected[group] = [...before[group].filter(raw=>!belongs(raw)),...after[group].filter(belongs)].sort();
                }
            } else if (group in after) expected[group]=after[group];
        }
        docs[current]=expected;
        return !same(expected,after);
    }
    async function mutate(area, method, api, args) {
        const title = describe(area, method, args);
        if (method==='startAutoRouting') await sleep(700);
        await boundary(title);
        const before = docs[current];
        let pauseAfterRoute = false;
        let result = await api[method](...args);
        if (method==='startAutoRouting') {
            routingJob(result);
            // A native routing job owns the canvas until its status is terminal.
            // Never announce a handoff, save or replay while it may still write.
            routing = true;
            const status = await waitForRouting(api,result.jobId,async state => {
                const progress = Number.isFinite(state.progress) ? ' · '+state.progress+'%' : '';
                const reason = await active() !== current ? '检测到切换文档，等待布线结束后接管。' : '';
                const action = await hud('step',{label:'LCEDA 自动布线'+progress,reason});
                if (action==='pause') pauseAfterRoute=true;
                else require(action==='go','Live control ended');
            });
            result = {jobId:result.jobId,aleceRoute:status};
            if (selected && (await host.pcb_SelectControl.getAllSelectedPrimitives_PrimitiveId()).length)
                uncertain = true;
        }
        if (method==='importChanges') {
            await sleep(1400);
            require(await active()===current, 'View changed during import');
            await importedIds();
        }
        if (method==='createSchematicPage') {
            await sleep(1250);
            const updated = await tree();
            require(!pages.includes(result) && same([...pages,result].sort(),[...updated].sort()),
                'Cannot identify new schematic page');
            pages = updated;
            return result;
        }
        if (method==='setTheNumberOfCopperLayers' || method==='save') await sleep(500);
        if (method==='save' && area==='pcb_Document') saved = true;
        // A resolved create/modify may precede the editor's primitive index.
        // Re-read, never re-issue a mutation, while its own readback is pending.
        if (['create','modify','createNetFlag','done'].includes(method)) await sleep(100);
        let after = await snapshot(current);
        const pending = () => {
            if (method==='create' && area==='sch_PrimitiveWire')
                return same(after.wires,before.wires);
            if (method==='done' && area==='sch_PrimitivePin')
                return same(after.pins,before.pins);
            if (method==='modify' && area==='pcb_PrimitiveComponent') {
                const at = after.parts[args[0]]?.at;
                return !at || Math.abs(at[0]-args[1].x)>.01 || Math.abs(at[1]-args[1].y)>.01 ||
                    !sameRotation(args[1].rotation,at[2]);
            }
            if (method==='modify' && area==='sch_PrimitiveComponent')
                return after.parts[args[0]]?.ref!==args[1].designator;
            if (method==='create' && area.endsWith('Component'))
                return !after.parts[result?.getState_PrimitiveId?.()];
            return false;
        };
        for (let i=0;i<8 && pending();i++) {
            await sleep(100);
            after = await snapshot(current);
        }
        const overlap = detectOverlap(area,method,args,method==='done' ? api : result,before,after);
        if (overlap || selected || sheetChanged || uncertain || pauseAfterRoute) {
            if (overlap) uncertain=true;
            // A pause acknowledged while the native router owned the board must
            // reach an actual idle state before any further write is considered.
            if (pauseAfterRoute) await handoff();
            await boundary(title);
        }
        if (area==='pcb_PrimitiveComponent' && method==='modify' && after.parts[args[0]]) {
            placed.add(after.parts[args[0]].ref);
        }
        if (area==='pcb_PrimitivePolyline') await host.pcb_Document.zoomToBoardOutline();
        if (area.endsWith('Component') || area==='pcb_PrimitivePolyline') await sleep(250);
        if (method==='modify' && area==='pcb_PrimitiveComponent' && placed.size===Object.keys(after.parts).length) {
            await boundary('封装摆放完成 · 可接管调整位置');
            await sleep(3000);
        }
        return result;
    }
    // Scope interception to the supplied drawing program. Readback always uses
    // the original API, never a proxy and never a mock of the editor.
    const guarded = new Proxy({}, {get(_,area) {
        const api = host[area];
        if (!api || !/^(pcb_|sch_|dmt_Schematic)/.test(area)) return api;
        return new Proxy({}, {get(_,method) {
            if (Object.hasOwn(operations,method)) return (...args)=>mutate(area,method,api,args);
            const value = api[method];
            return typeof value==='function' ? value.bind(api) : value;
        }});
    }});
    try {
        const value = await run(guarded,controls);
        await controls.finish();
        return value;
    } finally {
        for (const [api,id] of listeners) {
            try {api.removeEventListener(id);} catch { /* Session may already be gone. */ }
        }
    }
}
