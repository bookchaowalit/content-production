import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'vitest';

const read = (file: string) => readFileSync(file, 'utf8');
const names = (text: string) => [...new Set(Array.from(text.matchAll(/["']\/fonts\/([^"']+)["']/g), (match) => String(match[1])))].sort();
const used = names(read('app/fonts.css'));

test('every font file in the CSS is in public/fonts, and none is left over', () => {
  assert.ok(used.length > 0);
  assert.deepEqual(used, readdirSync('public/fonts').filter((file) => file.endsWith('.woff2')).sort());
});

test('a font file name changes with its content, since browsers keep it for a year', () => {
  for (const file of used) {
    const hash = createHash('sha256').update(readFileSync(`public/fonts/${file}`)).digest('hex');
    assert.equal(file.split('.').at(-2), hash.slice(0, 8), file);
  }
});

test('preloaded fonts are ones the CSS uses', () => {
  for (const file of names(read('app/fonts.ts'))) assert.ok(used.includes(file), file);
});

test('the build does not fetch fonts from Google', () => {
  for (const file of ['app/fonts.ts', 'app/layout.tsx']) assert.doesNotMatch(read(file), /from ["']next\/font\/google["']/);
});
