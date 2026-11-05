import path from "node:path";
import { fileURLToPath } from "node:url";

export const componentRoot = path.dirname(fileURLToPath(import.meta.url));
const mobile = path.join(componentRoot, "mobile");

export function inspirationAliases() {
  return {
    name: "inspiration-android-host-boundary",
    setup(build) {
      build.onResolve({ filter: /component-host-api\.js$/ }, () => ({ path: path.join(mobile, "host-api.ts") }));
      build.onResolve({ filter: /component-runtime-adapter\.js$/ }, () => ({ path: path.join(mobile, "host-adapter.tsx") }));
    },
  };
}

export function inspirationBuildOptions({ outdir, nodePaths = [] }) {
  return {
    entryPoints: [path.join(mobile, "entry.tsx")], outdir,
    entryNames: "inspiration", bundle: true, platform: "browser", format: "iife",
    globalName: "YichenInspiration", target: ["chrome110"], jsx: "automatic",
    minify: true, sourcemap: false, charset: "utf8", legalComments: "none",
    define: { "process.env.NODE_ENV": '"production"' },
    nodePaths, plugins: [inspirationAliases()],
    metafile: true,
  };
}
