// Materialize the editor's own frame before the first placement.
await openDoc(identity.page);
check(!(await SC.getAll('part', false)).length && !(await SW.getAll()).length, 'Nonempty sheet');
check(await SD.save(), 'Cannot read the default sheet');
await pause(800);
return {identity};
