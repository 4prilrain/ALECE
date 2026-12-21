// A project may be reported ready before its initial sheet and board exist.
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const check = (ok, reason) => { if (!ok) throw new Error(reason); };
const id = c => c.getState_PrimitiveId();
const ref = c => c.getState_Designator();
const SC = eda.sch_PrimitiveComponent, PC = eda.pcb_PrimitiveComponent;
const SD = eda.sch_Document, PD = eda.pcb_Document;
const SW = eda.sch_PrimitiveWire;
const mm = x => Math.round(x * 1000 / 25.4 * 1000) / 1000;
async function identityOfProject() {
    for (let n = 0; n < 60; n++) {
        await pause(300);
        const p = await eda.dmt_Project.getCurrentProjectInfo();
        if (!p?.uuid) continue;
        const boards = await eda.dmt_Board.getAllBoardsInfo();
        const board = boards?.[0];
        if (!board?.pcb?.uuid || !board?.schematic?.page?.[0]?.uuid) continue;
        check(p.name.split('/').pop() === input.name && boards.length === 1 &&
              board.schematic.page.length === (input.studyPages ?? 1) && board.parentProjectUuid === p.uuid,
              'Unexpected project or extra documents');
        check(await eda.dmt_Project.waitForReady(undefined, 15000), 'Project not ready');
        return {project:p.uuid, board:board.uuid, sch:board.schematic.uuid,
                page:board.schematic.page[0].uuid, pcb:board.pcb.uuid};
    }
    throw new Error('No complete project tree');
}
const identity = await identityOfProject();
if (input.expected) {
    for (const key of Object.keys(identity)) {
        check(identity[key] === input.expected[key], 'Changed document: ' + key);
    }
}
async function openDoc(uuid) {
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    check(tab, 'Cannot open document');
    await eda.dmt_EditorControl.activateDocument(tab);
    await pause(600);
    await eda.dmt_EditorControl.waitForDocumentReady(tab, 15000);
    check((await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid === uuid, 'Wrong document');
    return tab;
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
