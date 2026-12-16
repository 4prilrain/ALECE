// The bridge module defines its high-current geometry. Do not use a default
// signal-width autorouter for the power trunks. These are preliminary widths.
await openDoc(identity.pcb);
const lines=eda.pcb_PrimitiveLine, vias=eda.pcb_PrimitiveVia;
check((await PC.getAll()).length===input.count && !(await lines.getAll()).length && !(await vias.getAll()).length,'Unexpected routing base');
let fixed=0;
for(let i=0;i<input.studyPages;i++) {
    const dx=52*i;
    async function track(net,layer,width,...pts){
        for(let k=1;k<pts.length;k++){
            const [x,y]=pts[k-1], [u,v]=pts[k];
            check(await lines.create(net,layer,mm(x+dx),mm(y),mm(u+dx),mm(v),mm(width),width>0.5),'Trunk '+net);
            fixed++;
        }
    }
    async function array(net,x,y){
        for(const vx of [-1.2,0,1.2]) for(const vy of [-0.6,0.6]){
            check(await vias.create(net,mm(x+dx+vx),mm(y+vy),16,32,0),'Via '+net);
        }
    }
    const vin='VIN'+(i+1), ls='LS'+(i+1);
    await track(vin,1,2.45,[14.5,74],[14.5,66.5],[46,66.5]);
    await track(ls,1,2.4,[19.36,43.8],[44.25,43.8]);
    await track(ls,1,2.2,[40.93,43.8],[40.93,42]);
    for(const [j,phase] of ['A','B','C'].entries()){
        const net=phase+(i+1), x=20+j*13, a=x-0.64, to=37+5*j;
        await track(vin,1,2.45,[x,66.5],[x,60.4]);
        await track(vin,1,1.4,[x-1.9,63],[x+1.9,63]);
        await track(net,1,1.4,[x-1.9,52],[x+1.9,52]);
        await track(net,1,2.45,[x,49.4],[x,52.4],[a,53.04],[a,55.6]);
        for(const b of [a-1.27,a,a+1.27]){
            await track(net,1,0.85,[b,55],[b,57]);
            await track(ls,1,0.85,[Math.min(b,44.25),43.8],[b,46]);
        }
        await track(net,1,2.2,[a-0.75,54.2],[a+0.75,54.2]);
        await track(net,2,2.2,[a-0.75,54.2],[a+0.75,54.2]);
        await array(net,a,54.2);
        await track(net,2,2.45,[a,54.2],[to,54.2+to-a],[to,74]);
    }
    await track('GND',1,2.35,[47.07,42],[49.4,42]);
    await array('GND',49.4,42);
    await track('GND',2,2.45,[49.4,42],[17,42],[10,49],[10,64.5],[19.5,74]);
    // Reuse only the fanout for this exact checked geometry, in tenths of mm.
    const rename = net => net==='GND' || (input.shared && net==='PWM') ? net : net.replace(/1$/, '')+(i+1);
    for(const [net,layer,...path] of input.paths){
        const pts=[];
        for(let j=0;j<path.length;j+=2)pts.push([path[j]*.1,path[j+1]*.1]);
        await track(rename(net),layer,0.16,...pts);
    }
    for(const [net,x,y] of input.holes){
        check(await vias.create(rename(net),mm(x*.1+dx),mm(y*.1),12,24,0),'Signal via '+net);
    }
    if(input.shared && input.studyPages>1){
        await track('PWM',1,0.2,[17.19,10],[17.19,5.5]);
        if(i>0) await track('PWM',1,0.2,[17.19-52,5.5],[17.19,5.5]);
    }
}
await pause(500); check(await PD.save(),'Copper save');
const pour=eda.pcb_PrimitivePour;
const [x,y,w,h]=[0.6,0.6,13.4+52*input.studyPages,81.4].map(mm);
const polygon=eda.pcb_MathPolygon.createPolygon([x,y,'L',x,h,w,h,w,y,x,y]);
check(await pour.create('GND',2,polygon,'solid',false,'GND',0,6,false),'Ground plane');
await pour.rebuildAllCopperRegions();
await pause(1400);check(await PD.save(),'Routing save');await pause(1200);
return {identity,fixed, method:'bridge-bank'};
