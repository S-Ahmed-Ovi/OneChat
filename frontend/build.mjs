// Builds dist/widget/onechat.js (IIFE, size-checked), dist/console/ (React app, served at /app/) and dist/site/
// (landing page and integration guide, served at /).
// Usage: node build.mjs [--watch]   Env: ONECHAT_NODE_MODULES=extra module dir (used in the sandbox build)
import { createRequire } from "node:module";
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { gzipSync, brotliCompressSync } from "node:zlib";
import { delimiter, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const extra = (process.env.ONECHAT_NODE_MODULES || "").split(delimiter).filter(Boolean);
const require = createRequire(import.meta.url);
function load(name) {
  try { return require(name); } catch { /* fall through */ }
  for (const dir of extra) { try { return require(join(dir, name)); } catch { /* next */ } }
  throw new Error(`Cannot find ${name}; run npm ci or set ONECHAT_NODE_MODULES`);
}
const esbuild = load("esbuild");
const pkg = JSON.parse(readFileSync(join(here, "package.json"), "utf8"));
const out = join(here, "dist");
const BUDGET_GZIP = 40 * 1024;

rmSync(out, { recursive: true, force: true });
mkdirSync(join(out, "widget", "fonts"), { recursive: true });
mkdirSync(join(out, "console", "fonts"), { recursive: true });

const common = { bundle: true, minify: true, legalComments: "none", nodePaths: extra, logLevel: "warning" };

// ---------------------------------------------------------------------------------------- widget
const w = await esbuild.build({
  ...common, entryPoints: [join(here, "src/widget/index.ts")], outfile: join(out, "widget/onechat.js"),
  format: "iife", target: ["es2020"], metafile: true,
  define: { __VERSION__: JSON.stringify(pkg.version) },
});
const js = readFileSync(join(out, "widget/onechat.js"));
const parts = {};
for (const [file, info] of Object.entries(w.metafile.outputs[Object.keys(w.metafile.outputs)[0]].inputs)) {
  parts[file.replace(/^.*src\/widget\//, "")] = info.bytesInOutput;
}
const size = { raw: js.length, gzip: gzipSync(js, { level: 9 }).length, brotli: brotliCompressSync(js).length, budget_gzip: BUDGET_GZIP, parts_minified_bytes: parts };
writeFileSync(join(out, "widget/size.json"), JSON.stringify(size, null, 2));
cpSync(join(here, "public/fonts"), join(out, "widget/fonts"), { recursive: true });
console.log(`widget: ${size.raw} B minified, ${size.gzip} B gzip, ${size.brotli} B brotli (budget ${BUDGET_GZIP} B gzip)`);
if (size.gzip > BUDGET_GZIP) { console.error("widget is over the 40 KB gzip budget"); process.exit(1); }

// ---------------------------------------------------------------------------------------- console
await esbuild.build({
  ...common, entryPoints: { app: join(here, "src/console/main.tsx") }, outdir: join(out, "console"),
  format: "esm", target: ["es2022"], jsx: "automatic", loader: { ".woff": "file" }, entryNames: "[name]-[hash]",
  assetNames: "fonts/[name]", define: { "process.env.NODE_ENV": '"production"' }, metafile: true, splitting: false,
  external: ["./fonts/*"],
}).then((r) => {
  const outs = Object.keys(r.metafile.outputs).map((f) => f.split("/").pop());
  const appJs = outs.find((f) => f.endsWith(".js"));
  const appCss = outs.find((f) => f.endsWith(".css"));
  const html = readFileSync(join(here, "src/console/index.html"), "utf8").replace("%JS%", appJs).replace("%CSS%", appCss || "");
  writeFileSync(join(out, "console/index.html"), html);
  const bytes = readFileSync(join(out, "console", appJs));
  console.log(`console: ${appJs} ${bytes.length} B minified, ${gzipSync(bytes).length} B gzip`);
});
cpSync(join(here, "public/fonts"), join(out, "console/fonts"), { recursive: true });
if (existsSync(join(here, "public/favicon.svg"))) cpSync(join(here, "public/favicon.svg"), join(out, "console/favicon.svg"));

// ---------------------------------------------------------------------------------------- landing site
// Plain HTML/CSS/JS. English text from the I18N table in site.js is written into empty data-i18n elements, so the
// pages read fully without JavaScript and to search engines; site.js swaps in Bangla when chosen.
{
  const siteOut = join(out, "site");
  cpSync(join(here, "site"), siteOut, { recursive: true });
  cpSync(join(here, "src/shared/tokens.css"), join(siteOut, "tokens.css"));
  cpSync(join(here, "public/fonts"), join(siteOut, "fonts"), { recursive: true });
  if (existsSync(join(here, "public/favicon.svg"))) cpSync(join(here, "public/favicon.svg"), join(siteOut, "favicon.svg"));
  const src = readFileSync(join(here, "site/site.js"), "utf8");
  const start = src.indexOf("var I18N = ") + "var I18N = ".length;
  const end = src.indexOf("\n  };\n", start) + 4;
  const en = new Function(`return (${src.slice(start, end)});`)().en;
  const esc = (v) => v.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  for (const page of ["index.html", "docs/index.html"]) {
    const file = join(siteOut, page);
    let html = readFileSync(file, "utf8");
    html = html.replace(/(data-i18n(-html)?="(\w+)"[^>]*>)(<\/)/g, (m, open, isHtml, key, close) => {
      if (!(key in en)) throw new Error(`site: no English text for ${key}`);
      return open + (isHtml ? en[key] : esc(en[key])) + close;
    });
    writeFileSync(file, html);
  }
  console.log("site: index.html, docs/index.html, 404.html");
}
