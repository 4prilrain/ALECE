// A project may be reported ready before its initial sheet and board exist.
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const check = (ok, reason) => {
    if (!ok) {
        const error = new Error(reason);
        error.aleceCheck = true;
        throw error;
    }
};
const id = c => c.getState_PrimitiveId();
const ref = c => c.getState_Designator();
const SC = eda.sch_PrimitiveComponent, PC = eda.pcb_PrimitiveComponent;
const SD = eda.sch_Document, PD = eda.pcb_Document;
const SW = eda.sch_PrimitiveWire;
const mm = x => Math.round(x * 1000 / 25.4 * 1000) / 1000;
async function identityOfProject() {
    // The project tree is asynchronous. Wait on the target project UUID
    // before counting its sheets. Never accept an earlier snapshot as ready.
    let target;
    for (let n = 0; n < 60; n++) {
        await pause(300);
        const p = await eda.dmt_Project.getCurrentProjectInfo();
        if (!p?.uuid) continue;
        check(p.name.split('/').pop() === input.name && (!target || p.uuid === target),
              'Unexpected project');
        if (!target) {
            target = p.uuid;
            check(await eda.dmt_Project.waitForReady(target, 15000), 'Project not ready');
        }
        const boards = await eda.dmt_Board.getAllBoardsInfo();
        const board = boards?.[0];
        if (!board?.pcb?.uuid || !board?.schematic?.page?.[0]?.uuid) continue;
        const current = await eda.dmt_Project.getCurrentProjectInfo();
        check(current?.uuid === target && current.name.split('/').pop() === input.name && boards.length === 1 &&
              board.schematic.page.length === (input.studyPages ?? 1) && board.parentProjectUuid === p.uuid,
              'Unexpected project or extra documents');
        return {project:p.uuid, board:board.uuid, sch:board.schematic.uuid,
                page:board.schematic.page[0].uuid, pcb:board.pcb.uuid};
    }
    check(false, 'No complete project tree');
}
async function verifiedIdentity() {
    try {
        const result = await identityOfProject();
        if (input.expected) {
            for (const key of Object.keys(result)) {
                check(result[key] === input.expected[key], 'Changed document: ' + key);
            }
        }
        return result;
    } catch (error) {
        if (typeof aleceReadingProject === 'undefined') throw error;
        // An identity mismatch or an incomplete tree is a failed check.
        // A rejected project read can be considered only after session closure.
        const kind = error?.aleceCheck || error instanceof TypeError ||
            error instanceof SyntaxError || error instanceof ReferenceError ||
            error instanceof RangeError ? 'check' : 'host';
        throw new Error('ALECE_OBSERVE[project,'+kind+'] '+String(error));
    }
}
const identity = await verifiedIdentity();
async function openDoc(uuid) {
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    check(tab, 'Cannot open document');
    await eda.dmt_EditorControl.activateDocument(tab);
    check(await eda.dmt_EditorControl.waitForDocumentReady(tab, 30000) === true,
        'Document not ready');
    // Readiness and selection are separate observations. Never reopen a tab.
    for (let n=0; n<25; n++) {
        if ((await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid === uuid) return tab;
        if (n<24) await pause(100);
    }
    check(false, 'Wrong document');
}

async function settledSheets(uuid) {
    const state=await SD.waitForAllDocsConsistent({timeoutMs:30000});
    check(state?.ok===true && state.timeout===false &&
        (await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid===uuid,
        'Schematic pages did not settle');
}

function deviceGroups(codes, hits) {
    const groups=new Map(codes.map(code=>[code,[]]));
    check(Array.isArray(hits),'Device lookup unavailable');
    for (const row of hits) {
        const code=row?.otherProperty?.['Supplier Part'];
        check(groups.has(code),'Unrequested device in library response');
        groups.get(code).push(row);
    }
    return groups;
}

// Only share immutable reads inside this invocation and this system library.
// A new lookup, drawing or revision must observe the library again.
function geometryReader(library) {
    const footprints = new Map(), symbols = new Map(), units = new Map();
    return {
        async footprint(uuid) {
            if (!footprints.has(uuid)) {
                footprints.set(uuid, await eda.lib_Footprint.getGeometry(uuid, library));
            }
            return footprints.get(uuid);
        },
        async symbol(uuid) {
            if (!symbols.has(uuid)) symbols.set(uuid, await eda.lib_Symbol.get(uuid, library));
            return symbols.get(uuid);
        },
        async unit(uuid, name) {
            if (!units.has(uuid)) units.set(uuid, new Map());
            const named = units.get(uuid);
            if (!named.has(name)) named.set(name, await eda.lib_Symbol.getGeometry(uuid, library, name));
            return named.get(name);
        },
    };
}

async function devicesByCode(requested, library) {
    const codes=[...new Set(requested)];
    const result=new Map();
    for (let i=0; i<codes.length; i+=15) {
        const batch=codes.slice(i,i+15);
        const hits=await eda.lib_Device.getByLcscIds(batch,library,true);
        for (const [code,rows] of deviceGroups(batch,hits)) result.set(code,rows);
    }
    return result;
}

function measurePad(p) {
    return {number:String(p.getState_PadNumber?.() ?? p.getState_Number()),
        net:p.getState_Net(), x:p.getState_X(), y:p.getState_Y(), layer:p.getState_Layer(),
        shape:p.getState_Pad(), hole:p.getState_Hole(),
        rotation:p.getState_Rotation(), plated:p.getState_Metallization(),
        dx:p.getState_HoleOffsetX?.(), dy:p.getState_HoleOffsetY?.()};
}
function measureMounts(pads) {
    return pads.filter(p => /^H[0-9]+$/.test(p.getState_PadNumber())).map(p => ({
        number:p.getState_PadNumber(), layer:p.getState_Layer(), net:p.getState_Net(),
        x:p.getState_X(), y:p.getState_Y(), hole:p.getState_Hole(), pad:p.getState_Pad(),
        plated:p.getState_Metallization(), dx:p.getState_HoleOffsetX(), dy:p.getState_HoleOffsetY()
    }));
}
