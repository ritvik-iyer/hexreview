import assert from "node:assert/strict";
import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { HOOK_VERSION } from "../src/ws_hook_core.ts";

const EXT_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

test("manifest uses least-privilege activeTab without broad tabs permission", () => {
  const manifest = JSON.parse(readFileSync(resolve(EXT_ROOT, "manifest.json"), "utf8"));
  assert.ok(Array.isArray(manifest.permissions));
  assert.ok(!manifest.permissions.includes("tabs"), "manifest must not request broad 'tabs' permission");
  assert.ok(manifest.permissions.includes("activeTab"), "manifest should request 'activeTab'");
  assert.ok(manifest.permissions.includes("storage"));
  assert.match(manifest.name, /HexReview/);
});

test("manifest defines 16/48/128 PNG icons that exist on disk", () => {
  const manifest = JSON.parse(readFileSync(resolve(EXT_ROOT, "manifest.json"), "utf8"));
  for (const sz of ["16", "48", "128"]) {
    const iconRel = manifest.icons?.[sz];
    assert.ok(iconRel, `missing icons.${sz}`);
    assert.equal(manifest.action?.default_icon?.[sz], iconRel);
    const full = resolve(EXT_ROOT, iconRel);
    assert.ok(existsSync(full), `icon file missing: ${iconRel}`);
    assert.ok(statSync(full).size > 100, `icon file looks empty: ${iconRel}`);
  }
});

test("extension manifest, package.json, and HOOK_VERSION match in lockstep", () => {
  const manifest = JSON.parse(readFileSync(resolve(EXT_ROOT, "manifest.json"), "utf8"));
  const pkg = JSON.parse(readFileSync(resolve(EXT_ROOT, "package.json"), "utf8"));
  assert.equal(manifest.version, pkg.version);
  assert.equal(manifest.version, HOOK_VERSION);
});

test("popup and background enforce post-game lock with no JSON export", () => {
  const popupSrc = readFileSync(resolve(EXT_ROOT, "src/popup.ts"), "utf8");
  const bgSrc = readFileSync(resolve(EXT_ROOT, "src/background.ts"), "utf8");
  assert.ok(!popupSrc.includes("downloadJson"), "popup should not expose live JSON export");
  assert.ok(bgSrc.includes('status === "recording"'), "background worker must block uploads during recording");
});
