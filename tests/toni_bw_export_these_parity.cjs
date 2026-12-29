/* #470 D: run the browser's own filterRows from node, on the records the server packed. */
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const root = process.cwd();
const window = {};
const ctx = { window, document: { querySelector: () => null } };
vm.createContext(ctx);

function run(relative) {
  const file = path.join(root, relative);
  vm.runInContext(fs.readFileSync(file, 'utf8'), ctx, { filename: relative });
}
function walk(dir, out = []) {
  if (!fs.existsSync(path.join(root, dir))) return out;
  for (const entry of fs.readdirSync(path.join(root, dir), { withFileTypes: true })) {
    const rel = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(rel, out);
    else if (entry.name.endsWith('.js')) out.push(rel);
  }
  return out;
}
function hasSize() {
  return !!(window.BrickSize && window.BrickSize.parse && window.BrickSize.matches);
}

// bw-collection.js reads window.BrickFormatting.nowrapTail while it loads, so formatting goes first.
run('static/web/toni/formatting.js');

// The size parser/matcher may live in its own file; load the candidates (size-named first) before the
// list script. A non-list script may need a real DOM, which this harness does not provide: skip it.
const candidates = walk('static').filter(f => !f.endsWith('formatting.js') && !f.endsWith('bw-collection.js'));
candidates.sort((a, b) =>
  (/size/i.test(path.basename(b)) ? 1 : 0) - (/size/i.test(path.basename(a)) ? 1 : 0) || a.localeCompare(b));
for (const file of candidates) {
  if (hasSize()) break;
  try { run(file); } catch (_) { /* unrelated browser script */ }
}

run('static/web/toni/bw-collection.js');
if (typeof window.BrickCollection?.filterRows !== 'function') {
  throw new Error('bw-collection.js did not export BrickCollection.filterRows');
}

// The first argument is either rows already named, or the packed payload, which the browser's own decoder reads.
const data = JSON.parse(process.argv[2]);
const rows = Array.isArray(data) ? data
  : window.BrickCollection.decodeRecords(data).map((row, index) => ({ ...row, id: String(index), index }));
const cases = JSON.parse(process.argv[3]);
console.log(JSON.stringify(cases.map(({ query, filters }) =>
  window.BrickCollection.filterRows(rows, query, filters).map(row => row.id))));
