// Parse without executing. The EDA host runs common + each step inside an async function.
const fs = require('node:fs');
const vm = require('node:vm');
const read = (file) => fs.readFileSync(file, 'utf8');
for (const dir of ['alece/desk', 'alece/eda', 'tests']) {
  for (const file of fs.readdirSync(dir).filter((f) => /\.c?js$/.test(f))) {
    const filename = `${dir}/${file}`;
    let code = read(filename);
    if (dir === 'alece/eda') {
      if (file === 'common.js') continue;
      code = `(async () => {const input = {};\n${read('alece/eda/common.js')}\n${code}\n})`;
    }
    new vm.Script(code, { filename });
  }
}
