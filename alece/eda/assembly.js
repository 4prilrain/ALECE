// Only read an authenticated copy. No editor save, upload or order API.
let exportStep='identity', readAttempt=1, firstFailure='none';
const reads=[];
try {
for (const key of ['board', 'sch', 'page', 'pcb']) {
    check(identity[key] === input.documents[key], 'Wrong copied document: ' + key);
}
exportStep='open';
await openDoc(identity.pcb);
await pause(850);
const make = eda.pcb_ManufactureData;
const files = {};
const pcbOnly=input.gerber===true && input.boardStep===false && input.fitOnly===false;
async function confirmBoard() {
    check((await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid===identity.pcb &&
        (await eda.dmt_Project.getCurrentProjectInfo())?.uuid===identity.project,'Changed board');
}
async function loadFile(stage, read, csv) {
    // The manufacture API returns a File in memory. Wait for all of them
    // before the first filesystem call. A file save is never repeated.
    for (readAttempt=1; readAttempt<=2; readAttempt++) {
        exportStep=stage;
        const start=Date.now();
        let file, status;
        try {
            file=await read();
            status=file===undefined ? 'empty' : 'ok';
        } catch(error) {
            if (/timeout|timed out|超时/i.test(String(error)) || error?.aleceCheck ||
                error instanceof SyntaxError || error instanceof TypeError ||
                error instanceof ReferenceError || error instanceof RangeError) throw error;
            status='rejected';
        }
        reads.push({stage,status,elapsedMs:Math.max(0,Date.now()-start)});
        if (status==='ok') {
            check(file?.size>0 && file.size<=64000000 && (!csv || file.type==='text/csv'),'Invalid file');
            return file;
        }
        // A single extra read across all exports, after a definite read
        // failure and before any file output. Never repeat a CLI invocation.
        if (!pcbOnly || firstFailure!=='none' || readAttempt!==1 || Object.keys(files).length) {
            throw new Error('No manufacturing file');
        }
        firstFailure=stage+'_'+status;
        exportStep='ready';
        await pause(1500);
        check(await eda.dmt_EditorControl.waitForDocumentReady(identity.pcb,30000)===true,'Document not ready');
        await confirmBoard();
    }
}
if (input.fitOnly === true || input.boardStep === true) {
    exportStep='step';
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
const pending=[
    ['bom','bom.csv',await loadFile('bom',()=>make.getBomFile('bom','csv'),true)],
    ['pnp','pnp.csv',await loadFile('pnp',()=>make.getPickAndPlaceFile('pnp','csv','mm'),true)]
];
if (input.gerber === true) {
    pending.push(['gerber','gerber.zip',await loadFile('gerber',()=>make.getGerberFile('alece-preflight'),false)]);
}
exportStep='ready';
await confirmBoard();
for (const [stage,name,file] of pending) {
    exportStep=stage+'_save';
    check(await eda.sys_FileSystem.saveFileToFileSystem(input.dest + '/' + name, file),'Export failed');
    files[name]=file.size;
}
return {identity,files,reads};
} catch (error) {
    const kind=/timeout|timed out|超时/i.test(String(error)) ? 'timeout' :
        error?.aleceCheck ? 'check' : 'host';
    throw new Error('ALECE_EXPORT['+exportStep+','+kind+','+firstFailure+']');
}
