import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { planningBackOverlay } from "../../web/planning-back-overlay.mjs";

const root = dirname(fileURLToPath(import.meta.url));
const dependencyRoot = process.env.YICHEN_UI_DEPENDENCIES || resolve(root, "../../web");
const require = createRequire(join(dependencyRoot, "package.json"));
const { build } = require("esbuild");
const output = join(root, "dist");
await mkdir(output, { recursive: true });
await build({
  absWorkingDir: root, entryPoints: ["mobile/index.tsx"], outfile: join(output, "planning.js"),
  bundle: true, format: "iife", target: "chrome120", jsx: "automatic", minify: true,
  nodePaths: [join(dependencyRoot, "node_modules"), resolve(dependencyRoot, "../../node_modules")],
  define: { "process.env.NODE_ENV": '"production"' },
  plugins: [planningBackOverlay(resolve(root, "../../web")), { name: "planning-inline-css", setup(builder) {
    builder.onResolve({ filter: /\.css\?inline$/ }, ({ path, resolveDir }) => ({
      path: resolve(resolveDir, path.slice(0, -7)), namespace: "planning-inline-css",
    }));
    builder.onLoad({ filter: /.*/, namespace: "planning-inline-css" }, async ({ path }) => ({
      contents: `export default ${JSON.stringify(await readFile(path, "utf8"))}`,
      loader: "js",
    }));
  } }],
});
await writeFile(join(output, "index.html"), '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="planning.css"></head><body><div id="planning-root"></div><script src="planning.js"></script></body></html>');
console.log(JSON.stringify({ built: true, output, requires_authenticated_native_host: true }));
