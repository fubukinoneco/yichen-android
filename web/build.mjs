import { build } from "esbuild";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { planningBackOverlay } from "./planning-back-overlay.mjs";
import "../components/journal/build.mjs";

const root = path.dirname(fileURLToPath(import.meta.url));
const output = path.resolve(root, "../app/src/main/assets/components");
await mkdir(output, { recursive: true });
await build({
  absWorkingDir: root,
  entryPoints: { main: "src/main.tsx", inspiration: "src/inspiration.ts", planning: "src/planning.ts" },
  outdir: output, format: "esm", splitting: true,
  external: ["./inspiration.js", "./planning.js"],
  bundle: true, minify: true, sourcemap: false,
  target: "chrome112", platform: "browser", jsx: "automatic",
  nodePaths: [path.join(root, "node_modules")],
  define: { "process.env.NODE_ENV": '"production"' },
  plugins: [planningBackOverlay(root), { name: "planning-inline-styles", setup(builder) {
    builder.onResolve({ filter: /\.css\?inline$/ }, (args) => ({
      path: path.resolve(args.resolveDir, args.path.slice(0, -7)), namespace: "planning-inline-css",
    }));
    builder.onLoad({ filter: /.*/, namespace: "planning-inline-css" }, async (args) => ({
      contents: `export default ${JSON.stringify(await readFile(args.path, "utf8"))}`, loader: "js",
    }));
  } }, { name: "android-inspiration-host", setup(builder) {
    builder.onResolve({ filter: /(?:component-host-api|component-runtime-adapter)\.js$/ }, (args) => {
      if (!args.importer.replaceAll("\\", "/").includes("/components/inspiration/upstream/")) return;
      const adapter = args.path.endsWith("component-host-api.js") ? "host-api.ts" : "host-adapter.tsx";
      return { path: path.resolve(root, "../components/inspiration/mobile", adapter) };
    });
  } }],
});
await build({
  absWorkingDir: root, entryPoints: ["src/page-host.ts"],
  outfile: path.join(output, "page-host.js"), bundle: true, format: "esm",
  minify: true, sourcemap: false, target: "chrome112", platform: "browser",
});
await writeFile(path.join(output, "index.html"), `<!doctype html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; connect-src 'none'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-src 'none'; object-src 'none'">
<title>易辰</title><link rel="stylesheet" href="main.css"></head>
<body><main id="component"></main><script src="main.js" type="module"></script></body></html>`, "utf8");
