import { createHash } from 'node:crypto';
import { readFile, readdir, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const target = path.join(root, 'third_party/data_chart_design');
const original = process.argv[2];
if (!original) throw new Error('Pass the original visualization directory; this explicit one-time audit never moves files');
const manifestPath = path.join(target, 'SOURCE_PROVENANCE.json');
try { await stat(manifestPath); throw new Error('Provenance already exists; do not repeat the immutable source audit'); } catch (error) { if (error.code !== 'ENOENT') throw error; }
const files = [];
async function walk(directory) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const file = path.join(directory, entry.name);
    if (entry.isDirectory()) await walk(file);
    else {
      const relative = path.relative(target, file).replaceAll('\\', '/');
      let from;
      if (relative.startsWith('prototype/')) from = path.join(original, 'data-chart-design-prototype', relative.slice('prototype/'.length));
      else if (relative.startsWith('upstream/archify/')) from = path.join(original, 'archify-philosophy-20261027/vendor/archify-81c6be8d87090670c45d08a8f97f9d29c5af0bec/archify', relative.slice('upstream/archify/'.length));
      else from = path.join(original, 'archify-philosophy-20261027/vendor', relative.slice('upstream/'.length));
      const [copy, source] = await Promise.all([readFile(file), readFile(from)]);
      if (!copy.equals(source)) throw new Error(`Copied source differs: ${relative}`);
      files.push({ path: relative, bytes: copy.length, sha256: createHash('sha256').update(copy).digest('hex'), source: path.relative(original, from).replaceAll('\\', '/') });
    }
  }
}
await walk(path.join(target, 'prototype'));
await walk(path.join(target, 'upstream'));
files.sort((left, right) => left.path.localeCompare(right.path, 'en'));
await writeFile(manifestPath, JSON.stringify({ schema_version: 1, copied_at: new Date().toISOString(), method: 'copy; originals preserved, no move/delete', original_directory: path.resolve(original), archify_revision: '81c6be8d87090670c45d08a8f97f9d29c5af0bec', files }, null, 2) + '\n', 'utf8');
console.log(`Recorded byte identity for ${files.length} copied source files`);
