// Read only the layer definitions in an empty, newly created LCEDA project.
// Never set a global physical configuration or modify an existing board.
await openDoc(identity.pcb);
check(!(await PC.getAll()).length && !(await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length,
    'Board already in use');
const source=await eda.sys_FileManager.getDocumentSource();
check(typeof source==='string' && source.length<1000000, 'No native layer definitions');
const records=[];
for (const line of source.split('\n')) {
    if (!line.trim()) continue;
    const pos=line.indexOf('||');
    check(pos>0,'Unexpected document format');
    const head=JSON.parse(line.slice(0,pos));
    if (['DOCHEAD','CANVAS','LAYER','LAYER_PHYS'].includes(head.type)) {
        const body=JSON.parse(line.slice(pos+2).trim().replace(/\|$/,''));
        if (head.type==='DOCHEAD') {
            check(body.docType==='PCB' && body.uuid===identity.pcb && !records.length,'Wrong blank board');
        } else {
            records.push([head,body]);
        }
    }
}
const layers=await eda.pcb_Layer.getAllLayers();
return {identity,records,enabled:layers.filter(l=>l.type==='SIGNAL' && l.layerStatus===1).map(l=>l.id),
    stack:await eda.pcb_Layer.getStackup()};
