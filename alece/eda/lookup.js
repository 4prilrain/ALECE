// Library inspection only. No placement, edits or exports in this session.
await openDoc(identity.page);
const lib = await eda.lib_LibrariesList.getSystemLibraryUuid();
check(lib, 'Library not ready');
const geometry=geometryReader(lib);
const rows = [];
const modelOf = d => d.otherProperty?.['Manufacturer Part'];
const codeOf = d => d.otherProperty?.['Supplier Part'];
const byId = query => /^C[1-9][0-9]+$/.test(query);
const known = input.queries.map(query=>byId(query) ? query : input.identities?.[query]).filter(Boolean);
let catalog;
try { catalog=await devicesByCode(known,lib); }
catch { catalog=new Map(); } // Leave unresolved rows unavailable, never substitute a candidate.
for (const query of input.queries) {
    const row = {query, status:'unavailable', options:[]};
    rows.push(row);
    try {
        const byCode = byId(query);
        const bound = input.identities?.[query];
        if (!byCode && !bound) {
            const found = await eda.lib_Device.search(query, lib, undefined, undefined, 25, 1);
            check(Array.isArray(found), 'Search unavailable');
            const family = found.filter(d => typeof modelOf(d)==='string' && modelOf(d).toUpperCase().startsWith(query) && /^C[1-9][0-9]+$/.test(codeOf(d)));
            row.options = family.slice(0,5).map(d => ({mpn:modelOf(d), code:codeOf(d)}));
            const exact = family.filter(d => modelOf(d).toUpperCase() === query);
            if (exact.length !== 1) {
                row.status = exact.length ? 'ambiguous' : family.length ? 'family' : 'not_found';
                continue;
            }
            row.options = [{mpn:modelOf(exact[0]), code:codeOf(exact[0])}];
        }
        const code = byCode ? query : (bound || row.options[0].code);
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
        // Return only a short physical value, not arbitrary catalog prose.
        if(typeof p.Value==='string' && /^[0-9. ]{1,24}[mkKMuµμnp]?[ΩF]$/u.test(p.Value)) row.nominal=p.Value;
        row.status = 'no_geometry';
        if (!p.Symbol || !p.Footprint || !d.uuid) continue;
        // The default geometry only covers the first unit of a compound symbol.
        const meta = await geometry.symbol(p.Symbol);
        const names = meta?.subPartNames;
        if (meta?.uuid !== p.Symbol || meta.libraryUuid !== lib || !Array.isArray(names) ||
            !names.length || names.length > 32 || new Set(names).size !== names.length ||
            !names.every(n => typeof n === 'string' && n.trim() && n.length <= 128)) continue;
        const fp = await geometry.footprint(p.Footprint);
        if (!fp?.pads?.length || fp.pads.length > 512) continue;
        const pins = [], units = [];
        for (const name of names) {
            const unit = await geometry.unit(p.Symbol, name);
            // Single-unit symbols can omit the returned subPartName in LCEDA 4.1.128.
            if (!unit?.pins?.length || pins.length + unit.pins.length > 512 ||
                (unit.subPartName !== name && (names.length > 1 || unit.subPartName))) break;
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
                if (typeof value === "string" && value.length <= 32 && allowed.test(value))
                    row.ratings[key] = value;
            }
        }
        row.status = 'observed';
    } catch { /* Keep the failure local. Never retry by substituting another device. */ }
}
return {identity, library:lib, rows};
