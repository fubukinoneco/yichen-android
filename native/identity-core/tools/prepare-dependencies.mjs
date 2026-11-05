import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { dirname, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const core = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const cache = resolve(core, '.cache');
const vendor = resolve(cache, 'crate-vendor');
const downloads = resolve(cache, 'crate-downloads');
const existingDownloads = resolve(core, '..', '..', '.cache', 'native-deps', 'crate-downloads');
const tar = 'C:\\Windows\\System32\\tar.exe';
const sha256 = data => createHash('sha256').update(data).digest('hex');
await mkdir(vendor, { recursive: true });
await mkdir(downloads, { recursive: true });
const { registry_packages: packages } = JSON.parse(await readFile(resolve(cache, 'original-dependencies.json'), 'utf8'));
console.log(`Preparing ${packages.length} original-lock-pinned crates in the identity cache.`);
let prepared = 0;
for (const item of packages) {
    const key = `${item.name}-${item.version}`;
    if (!/^[A-Za-z0-9_.+-]+$/.test(key) || !/^[a-f0-9]{64}$/.test(item.checksum)) throw new Error(`Invalid locked crate ${key}`);
    const destination = resolve(vendor, key);
    if (!destination.startsWith(vendor + sep)) throw new Error('Crate escaped the identity cache.');
    try {
        const old = JSON.parse(await readFile(resolve(destination, '.cargo-checksum.json'), 'utf8'));
        if (old.package === item.checksum) { prepared++; continue; }
        throw new Error(`Existing crate has a conflicting checksum: ${key}`);
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
    const archive = resolve(downloads, `${key}.crate`);
    let data;
    let writeArchive = false;
    try { data = await readFile(archive); } catch (error) {
        if (error.code !== 'ENOENT') throw error;
        try { data = await readFile(resolve(existingDownloads, `${key}.crate`)); } catch (existingError) {
            if (existingError.code !== 'ENOENT') throw existingError;
            const url = `https://static.crates.io/crates/${item.name}/${key}.crate`;
            const response = await fetch(url, { signal: AbortSignal.timeout(120_000) });
            if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
            data = Buffer.from(await response.arrayBuffer());
        }
        writeArchive = true;
    }
    if (sha256(data) !== item.checksum) throw new Error(`Cached archive checksum failed: ${key}`);
    if (writeArchive) await writeFile(archive, data);
    const paths = execFileSync(tar, ['-tf', archive], { encoding: 'utf8', timeout: 30_000 }).trim().split(/\r?\n/);
    if (paths.some(path => !path.startsWith(`${key}/`) || path.split(/[\\/]/).includes('..') || /^[A-Za-z]:/.test(path))) {
        throw new Error(`Unsafe archive path: ${key}`);
    }
    const verbose = execFileSync(tar, ['-tvf', archive], { encoding: 'utf8', timeout: 30_000 });
    if (verbose.split(/\r?\n/).some(line => /^[lh]/.test(line))) throw new Error(`Archive links are not accepted: ${key}`);
    execFileSync(tar, ['-xf', archive, '-C', vendor], { timeout: 30_000 });
    const files = {};
    async function scan(directory) {
        for (const entry of await readdir(directory)) {
            const path = resolve(directory, entry);
            const stat = await lstat(path);
            if (stat.isSymbolicLink()) throw new Error(`Unexpected link in ${key}`);
            if (stat.isDirectory()) await scan(path);
            else if (stat.isFile() && entry !== '.cargo-checksum.json') {
                files[relative(destination, path).split(sep).join('/')] = sha256(await readFile(path));
            } else if (!stat.isFile()) throw new Error(`Unsupported archive entry in ${key}`);
        }
    }
    await scan(destination);
    await writeFile(resolve(destination, '.cargo-checksum.json'), JSON.stringify({ files, package: item.checksum }));
    if (++prepared % 20 === 0) console.log(`Prepared ${prepared}/${packages.length} crates.`);
}
console.log(`Prepared ${prepared}/${packages.length} crates; no desktop or existing native cache was modified.`);
