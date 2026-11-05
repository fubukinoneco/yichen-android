import { createRequire } from "node:module";
import path from "node:path";
import fs from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { parseArgs } from "node:util";
import { componentRoot, inspirationAliases, inspirationBuildOptions } from "./build-config.mjs";

const { values } = parseArgs({ options: { dependencies: { type: "string" }, output: { type: "string" } } });
if (!values.dependencies) throw new Error("Pass --dependencies with an existing offline node_modules directory.");
const dependencies = path.resolve(values.dependencies);
const require = createRequire(path.join(dependencies, "../package.json"));
const { build } = require("esbuild");
const output = path.resolve(values.output ?? path.join(componentRoot, ".test-build"));
const androidRoot = path.resolve(componentRoot, "../..");
const relative = path.relative(androidRoot, output);
if (!relative || relative.startsWith("..") || path.isAbsolute(relative)) throw new Error("Test output must stay below the Android root.");
await fs.mkdir(output, { recursive: true });
const upstreamTests = path.join(componentRoot, "upstream/apps/yichen-desktop-ui/tests");
const originals = (await fs.readdir(upstreamTests)).filter((name) => /\.test\.tsx?$/.test(name));
const mobileTests = (await fs.readdir(path.join(componentRoot, "tests"))).filter((name) => /\.test\.tsx?$/.test(name));
const inputs = [...originals.map((name) => path.join(upstreamTests, name)),
  ...mobileTests.map((name) => path.join(componentRoot, "tests", name))];
const outputs = [];
for (const input of inputs) {
  const outfile = path.join(output, path.basename(input).replace(/\.tsx?$/, ".cjs"));
  await build({ entryPoints: [input], outfile, bundle: true, platform: "node", format: "cjs",
    target: "node22", jsx: "automatic", nodePaths: [dependencies], plugins: [inspirationAliases()],
    define: { "process.env.NODE_ENV": '"development"' }, legalComments: "none" });
  outputs.push(outfile);
}
// This is a browser bundle/transpile gate, not an APK build or a paid-model run.
await build(inspirationBuildOptions({ outdir: path.join(output, "browser"), nodePaths: [dependencies] }));
const result = spawnSync(process.execPath, ["--test", "--test-concurrency=1", ...outputs], { stdio: "inherit", cwd: output });
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
