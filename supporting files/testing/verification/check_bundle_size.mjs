import assert from 'node:assert/strict';
import { readFile, readdir, stat } from 'node:fs/promises';

const assets = new URL('../../../frontend/dist/assets/', import.meta.url);
const scripts = (await readdir(assets)).filter(file => file.endsWith('.js'));
assert.ok(scripts.length > 1, 'The production build must emit split application chunks.');
const sizes = await Promise.all(scripts.map(async name => ({ name, size: (await stat(new URL(name, assets))).size })));
sizes.sort((left, right) => right.size - left.size);
assert.ok(sizes[0].size < 500_000, `${sizes[0].name} exceeds the 500 kB budget`);
const cssFiles = (await readdir(assets)).filter(file => file.endsWith('.css'));
const css = (await Promise.all(cssFiles.map(file => readFile(new URL(file, assets), 'utf8')))).join('');
for (const color of ['#011425', '#242424', '#1f4959', '#5c7c89', '#fff']) {
  assert.ok(css.includes(color), `Missing required palette value ${color}`);
}
console.log(`Verified ${scripts.length} JavaScript chunks. Largest: ${(sizes[0].size / 1000).toFixed(2)} kB. All palette values present.`);
