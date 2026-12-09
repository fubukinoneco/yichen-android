import {readFile, writeFile, mkdir} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";
import {createRequire} from "node:module";
const root = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.resolve(root, "../../web/package.json"));
const {createElement} = require("react");
const {renderToStaticMarkup} = require("react-dom/server");
const icons = require("lucide-react");
const manifest = JSON.parse(await readFile(path.join(root, "component.json"), "utf8"));
const files = {};
for (const name of ["index.html", "styles.css", "main.js", "book.js", "viewer.js"]) {
  let source = await readFile(path.join(root, "src", name), "utf8");
  if (name === "index.html") source = source.replace(/\{\{(\w+)\}\}/g, (_, icon) => {
    if (!icons[icon]) throw new Error(`Unknown icon: ${icon}`);
    return renderToStaticMarkup(createElement(icons[icon], {"aria-hidden":true, focusable:false}));
  });
  files[name] = source;
}
const output = path.join(root, "dist");
await mkdir(output, {recursive:true});
for (const [name, content] of Object.entries(files)) await writeFile(path.join(output, name), content);
await writeFile(path.join(output, "materials.json"), JSON.stringify({manifest, files}, null, 2) + "\n");
const bundled = path.resolve(root, "../../runtime/mobile_component_assets");
await mkdir(bundled, {recursive:true});
await writeFile(path.join(bundled, "journal.json"), JSON.stringify({manifest, files}) + "\n");
console.log(`Journal materials generated: ${Object.keys(files).length} files; approved journal APIs only.`);
