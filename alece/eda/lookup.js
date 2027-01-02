// Library inspection only. No placement, edits or exports in this session.
await openDoc(identity.page);
const lib = await eda.lib_LibrariesList.getSystemLibraryUuid();
check(lib, 'Library not ready');
const geometry=geometryReader(lib);
const rows = [];
const modelOf = d => d.otherProperty?.['Manufacturer Part'];
const codeOf = d => d.otherProperty?.['Supplier Part'];
const byId = query => /^C[1-9][0-9]*$/.test(query);
const known = input.queries.map(query=>byId(query) ? query : input.identities?.[query]).filter(Boolean);
let catalog;
try { catalog=await devicesByCode(known,lib); }
catch { catalog=new Map(); } // Leave unresolved rows unavailable, never substitute a candidate.
// Page size only controls transport. A stalled or malformed search cannot
// establish uniqueness, even if the first page contained an exact match.
async function searchFamily(query, family) {
    const size = 25, seen = new Set();
    for (let page=1; ; page++) {
        const found = await eda.lib_Device.search(query, lib, undefined, undefined, size, page);
        check(Array.isArray(found), 'Search unavailable');
        const before = seen.size;
        for (const d of found) {
            const mpn = modelOf(d), code = codeOf(d);
            // Some catalogues issue a fresh object ID on every page.
            // Only a distinct part identity establishes search progress.
            if (typeof mpn!=='string' || !mpn.trim() ||
                (mpn.toUpperCase().startsWith(query) && (typeof code!=='string' || !/^C[1-9][0-9]*$/.test(code))))
                return false;
            const key = JSON.stringify([code,mpn.toUpperCase()]);
            if (seen.has(key)) continue;
            seen.add(key);
            if (mpn.toUpperCase().startsWith(query))
                family.push({mpn,code});
        }
        if (found.length && seen.size === before) return false;
        if (found.length < size) return true;
    }
}
function sheetGeometry(unit) {
    const box = unit.fullBBox;
    if (!box) return;
    const bounds = [box.minX,box.minY,box.maxX,box.maxY];
    const pins = unit.pins.map(pin=>[pin.x,pin.y,pin.rotation]);
    const anchors = (unit.textAnchors ?? []).map(a=>[a.key,a.x,a.y,a.rotation,
        a.alignHorizontal ?? 'center',a.alignVertical ?? 'middle']);
    if (bounds.every(Number.isFinite) && pins.every(p=>p.every(Number.isFinite)) &&
        anchors.every(a=>typeof a[0]==='string' && a.slice(1,4).every(Number.isFinite)))
        return {bounds,pins,anchors};
}
for (const query of input.queries) {
    const row = {query, status:'unavailable', options:[]};
    rows.push(row);
    try {
        const byCode = byId(query);
        const bound = input.identities?.[query];
        let code = byCode ? query : bound;
        if (!code) {
            row.status = 'incomplete';
            if (!await searchFamily(query,row.options)) continue;
            row.status = 'unavailable';
            const exact = row.options.filter(d => d.mpn.toUpperCase() === query);
            if (exact.length !== 1) {
                row.status = exact.length ? 'ambiguous' : row.options.length ? 'family' : 'not_found';
                continue;
            }
            code = exact[0].code;
        }
        const hits = byCode || bound ? catalog.get(code) :
            (await devicesByCode([code],lib)).get(code);
        check(Array.isArray(hits), 'Lookup unavailable');
        if (hits.length !== 1) {
            row.status = hits.length ? 'ambiguous' : 'not_found';
            continue;
        }
        const d = hits[0], p = d.otherProperty;
        if (codeOf(d) !== code || !modelOf(d) || (!byCode && modelOf(d).toUpperCase() !== query)) {
            row.status = 'mismatch';
            continue;
        }
        if (bound) row.options = [{mpn:modelOf(d), code}];
        row.part = {code, mpn:modelOf(d), maker:p.Manufacturer || '', package:p['Supplier Footprint'] || '', device:d.uuid || '', symbol:p.Symbol || '', footprint:p.Footprint || ''};
        // Return only a physical value, not arbitrary catalog prose.
        if(typeof p.Value==='string' && /^[0-9. ]+[mkKMuµμnp]?[ΩF]$/u.test(p.Value)) row.nominal=p.Value;
        row.status = 'no_geometry';
        if (!p.Symbol || !p.Footprint || !d.uuid) continue;
        // The default geometry only covers the first unit of a compound symbol.
        const meta = await geometry.symbol(p.Symbol);
        const names = meta?.subPartNames;
        if (meta?.uuid !== p.Symbol || meta.libraryUuid !== lib || !Array.isArray(names) ||
            !names.length || new Set(names).size !== names.length ||
            !names.every(n => typeof n === 'string' && n.trim())) continue;
        const fp = await geometry.footprint(p.Footprint);
        if (!fp?.pads?.length) continue;
        const pins = [], units = [];
        for (const name of names) {
            const unit = await geometry.unit(p.Symbol, name);
            // Single-unit symbols can omit the returned subPartName in LCEDA 4.1.128.
            if (!unit?.pins?.length ||
                (unit.subPartName !== name && (names.length > 1 || unit.subPartName))) break;
            if (names.length===1) row.sheet = sheetGeometry(unit);
            units.push({name, returned: unit.subPartName || null, count: unit.pins.length});
            for (const pin of unit.pins) pins.push([String(pin.pinNumber ?? ''), String(pin.pinName ?? '')]);
        }
        if (units.length !== names.length) continue;
        row.sections = {declared: names, units};
        row.pins = pins;
        row.pads = fp.pads.map(pad => String(pad.padNumber ?? ''));
        if (input.measure === true) row.measurement = fp;
        if (input.measure === true || input.ratings === true) {
            // Read only compact, structured attributes. Never copy catalog
            // descriptions, stock, pricing, links or user fields into a review.
            const fields = {
                "JLCPCB Part Class": /^(?:Basic Part|Extended Part)$/,
                "Voltage Rating": /^[0-9]+(?:\.[0-9]+)? *[mk]?V$/,
                "Tolerance": /^(?:±|\+\/-)?[0-9]+(?:\.[0-9]+)?%$/,
                "Temperature Coefficient": /^(?:[A-Z][0-9][A-Z]|C0G|NP0|±?[0-9]+ppm\/(?:℃|°C))$/,
            };
            row.ratings = {};
            for (const [key, allowed] of Object.entries(fields)) {
                const value = p[key];
                if (typeof value === "string" && allowed.test(value))
                    row.ratings[key] = value;
            }
        }
        row.status = 'observed';
    } catch { /* Keep the failure local. Never retry by substituting another device. */ }
}
return {identity, library:lib, rows};
