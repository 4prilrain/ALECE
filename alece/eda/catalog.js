// Read one exact candidate in an isolated empty session; never use keyword rank.
await openDoc(identity.page);
const lib = await eda.lib_LibrariesList.getSystemLibraryUuid();
check(lib, 'Library not ready');
const candidates = await eda.lib_Device.searchByProperties({supplierId:'C8734'}, lib);
const exact = candidates.filter(d => d.otherProperty?.['Supplier Part'] === 'C8734');
check(exact.length === 1, 'No unique C8734');
const device = exact[0], p = device.otherProperty;
check(p.Symbol && p.Footprint && device.uuid, 'Missing catalog association');
const symbol = await eda.lib_Symbol.getGeometry(p.Symbol, lib);
const footprint = await eda.lib_Footprint.getGeometry(p.Footprint, lib);
check(symbol?.pins && footprint?.pads, 'Geometry not available');
return {identity, library:lib, device:device.uuid, symbol:p.Symbol, footprint:p.Footprint,
    code:p['Supplier Part'], mpn:p['Manufacturer Part'], package:p['Supplier Footprint'],
    pins:symbol.pins.map(pin=>({number:String(pin.pinNumber),name:pin.pinName})),
    pads:footprint.pads.map(pad=>String(pad.padNumber))};
