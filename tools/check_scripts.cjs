// Parse without executing. Mirror LCEDA.invoke for both writer modes.
const fs = require('node:fs');
const vm = require('node:vm');
const read = (file) => fs.readFileSync(file, 'utf8');
const common = read('alece/eda/common.js');
const live = read('alece/eda/live.js');
const routing = read('alece/eda/routing.js');
const visible = new Set(['frame', 'compose', 'draw', 'active', 'graph_route', 'study_route', 'transfer', 'place', 'route']);
for (const dir of ['alece/desk', 'alece/eda', 'tests']) {
  for (const file of fs.readdirSync(dir).filter((f) => /\.c?js$/.test(f))) {
    const filename = `${dir}/${file}`;
    let code = read(filename);
    if (dir === 'alece/eda') {
      const step = file.slice(0, -3);
      if (['common', 'live', 'routing'].includes(step)) continue;
      const helper = ['draw', 'graph_route'].includes(step) ? routing : '';
      const start = `(async () => {const input = {};\n${helper}\n`;
      if (visible.has(step)) {
        const writer = `${start}${live}
          return withDrawing(eda, __CLI__.args, async (eda, guardDrawing) => {
            ${common}
            await guardDrawing.start(identity);
            ${code}
          });
        })`;
        new vm.Script(writer, {filename: filename + ' (visible)'});
      }
      code = `${start}${common}\n${code}\n})`;
    }
    new vm.Script(code, { filename });
  }
}
