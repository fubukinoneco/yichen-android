import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { spawn } from "node:child_process";

const root = dirname(fileURLToPath(import.meta.url));
const android = resolve(root, "../..");
const dependencyRoot = process.env.YICHEN_UI_DEPENDENCIES || resolve(root, "../../web");
const require = createRequire(join(dependencyRoot, "package.json"));
const { build } = require("esbuild");
const tests = join(root, "upstream/apps/yichen-desktop-ui/tests");
const sources = (await readdir(tests)).filter(name => /^planning-.*\.test\.tsx?$/.test(name)).sort();
const output = join(android, ".cache/planning-native/frontend-tests");
const evidence = join(android, "evidence", `planning-frontend-${Date.now()}`);
await mkdir(output, { recursive: true });
await mkdir(evidence, { recursive: true });
await build({
  absWorkingDir: root, entryPoints: sources.map(name => join(tests, name)), outdir: output,
  outExtension: { ".js": ".cjs" }, bundle: true, format: "cjs", platform: "node",
  target: "node20", jsx: "automatic", nodePaths: [join(dependencyRoot, "node_modules"), resolve(dependencyRoot, "../../node_modules")],
  plugins: [{ name: "original-inline-styles", setup(builder) {
    builder.onResolve({ filter: /\.css\?inline$/ }, ({ path, resolveDir }) => ({
      path: resolve(resolveDir, path.slice(0, -7)), namespace: "original-style",
    }));
    builder.onLoad({ filter: /.*/, namespace: "original-style" }, async ({ path }) => ({
      contents: `export default ${JSON.stringify(await readFile(path, "utf8"))}`, loader: "js",
    }));
  } }],
});
const results = [];
for (const name of sources) {
  const file = join(output, name.replace(/\.tsx?$/, ".cjs"));
  const child = spawn(process.execPath, ["--test", file], { cwd: output, windowsHide: true,
    env: { ...process.env, TEMP: join(android, ".cache/tmp"), TMP: join(android, ".cache/tmp") } });
  const chunks = [];
  child.stdout.on("data", data => chunks.push(data));
  child.stderr.on("data", data => chunks.push(data));
  let timedOut = false;
  const timeout = setTimeout(() => { timedOut = true; child.kill(); }, 120_000);
  const exitCode = await new Promise((resolve, reject) => { child.once("error", reject); child.once("exit", resolve); });
  clearTimeout(timeout);
  const log = Buffer.concat(chunks).toString("utf8");
  await writeFile(join(evidence, name + ".log"), log);
  results.push({ name, exit_code: exitCode, timed_out: timedOut });
}
const passed = results.every(result => result.exit_code === 0 && !result.timed_out);
await writeFile(join(evidence, "report.json"), JSON.stringify({ original_snapshot_tests: true,
  no_network_model_or_device: true, passed, results }, null, 2));
console.log(JSON.stringify({ passed, original_files: sources.length, evidence }));
process.exitCode = passed ? 0 : 1;
