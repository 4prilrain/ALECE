// Only read an authenticated copy. No editor save, upload or order API.
for (const key of ['board', 'sch', 'page', 'pcb']) {
    check(identity[key] === input.documents[key], 'Wrong copied document: ' + key);
}
await openDoc(identity.pcb);
await pause(850);
const make = eda.pcb_ManufactureData;
const files = {};
async function exportTable(name, file) {
    check(file?.size && file.type === 'text/csv', 'No CSV data: ' + name);
    check(await eda.sys_FileSystem.saveFileToFileSystem(input.dest + '/' + name, file), 'Export failed: ' + name);
    files[name] = file.size;
}
if (input.fitOnly === true || input.boardStep === true) {
    // Optional mechanical data must not suppress a valid electrical design.
    // Do not retry or ignore uncertain file writes.
    let file;
    try {
        file = await make.get3DFile('board', 'step', ['Component Model'], 'Outfit', false);
    } catch (error) {
        if (input.fitOnly === true) throw error;
    }
    if (input.fitOnly === true || (file?.size && file.size <= 32000000)) {
        check(file?.size && await eda.sys_FileSystem.saveFileToFileSystem(input.dest + '/board.step', file), 'STEP export failed');
        if (input.fitOnly === true) return {identity, files: {'board.step': file.size}};
        files['board.step'] = file.size;
    }
}
await exportTable('bom.csv', await make.getBomFile('bom', 'csv'));
await exportTable('pnp.csv', await make.getPickAndPlaceFile('pnp', 'csv', 'mm'));
if (input.gerber === true) {
    const zip = await make.getGerberFile('alece-preflight');
    check(zip?.size && await eda.sys_FileSystem.saveFileToFileSystem(input.dest + '/gerber.zip', zip), 'Gerber export failed');
    files['gerber.zip'] = zip.size;
}
return {identity, files};
