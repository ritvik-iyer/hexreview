import { build } from "esbuild";
import { cpSync, mkdirSync, rmSync } from "node:fs";
import { resolve } from "node:path";

const distDir = resolve("dist");
rmSync(distDir, { recursive: true, force: true });
mkdirSync(distDir, { recursive: true });

await Promise.all([
  build({
    entryPoints: ["src/ws_hook.ts"],
    bundle: true,
    format: "iife",
    target: ["chrome114"],
    outfile: "dist/ws_hook.js",
  }),
  build({
    entryPoints: ["src/content.ts"],
    bundle: true,
    format: "iife",
    target: ["chrome114"],
    outfile: "dist/content.js",
  }),
  build({
    entryPoints: ["src/background.ts"],
    bundle: true,
    format: "esm",
    target: ["chrome114"],
    outfile: "dist/background.js",
  }),
  build({
    entryPoints: ["src/popup.ts"],
    bundle: true,
    format: "iife",
    target: ["chrome114"],
    outfile: "dist/popup.js",
  }),
]);

cpSync("manifest.json", "dist/manifest.json");
cpSync("src/popup.html", "dist/popup.html");
cpSync("src/popup.css", "dist/popup.css");
cpSync("icons", "dist/icons", { recursive: true });

console.log("Built Chrome extension cleanly into extension/dist/");
