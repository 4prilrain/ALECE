// One isolated ALECE header stub only. Never import the schematic into the PCB.
check(/^Repair-Keys-[a-f0-9]{12}$/.test(input.name) && input.expected, 'Not a repair copy');
const {endpoint, before, after} = input.edit;
check(/^J1\.[3-6]$/.test(endpoint) && before !== after &&
      [before, after].every(n => /^KEY_[A-Z_]+$/.test(n)), 'Unsafe change');
await openDoc(identity.page);
const header = (await SC.getAll('part', false)).filter(c => ref(c) === 'J1');
check(header.length === 1, 'Expected a single connector');
const pins = await SC.getAllPinsByPrimitiveId(id(header[0]));
const selected = pins.filter(p => String(p.getState_PinNumber()) === endpoint.slice(3));
check(selected.length === 1, 'Missing or ambiguous connector pin');
const pin = selected[0], x = pin.getState_X(), y = pin.getState_Y();
const rotation = pin.getState_Rotation();
check(rotation === 0 || rotation === 180, 'Unexpected orientation');
const tip = x + (rotation === 0 ? 55 : -55);
const touching = [];
for (const w of await SW.getAll()) {
    const path = w.getState_Line().flat();
    check(path.length >= 4 && path.length % 2 === 0 && path.every(Number.isFinite), 'Unknown wire geometry');
    for (let i = 0; i < path.length - 2; i += 2) {
        const [a,b,c,d] = path.slice(i, i+4);
        if (Math.min(a,c) <= Math.max(x,tip) && Math.max(a,c) >= Math.min(x,tip) &&
            Math.min(b,d) <= y && Math.max(b,d) >= y) {
            touching.push(w);
            break;
        }
    }
}
check(touching.length === 1, 'Branch or unexpected wire at connector');
const old = touching[0], geometry = old.getState_Line(), line = geometry.flat();
check(line.length === 4 && line[1] === y && line[3] === y &&
      ((line[0] === x && line[2] === tip) || (line[0] === tip && line[2] === x)) &&
      old.getState_Net() === before, 'Wire or net changed since inspection');
check(await SW.delete(id(old)), 'Cannot remove old stub');
check(await SW.create(geometry, after), 'Cannot recreate connector stub');
await pause(800);
check(await SD.save(), 'Cannot save schematic');
await pause(700);
return {identity, edit:input.edit, line};
