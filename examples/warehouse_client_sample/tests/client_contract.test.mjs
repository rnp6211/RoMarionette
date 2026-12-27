import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const ROOT = path.resolve(import.meta.dirname, "..");

test("TypeScript client src includes manifest, SSoT imports, and safety-stop hooks", () => {
  const manifestPath = path.join(ROOT, "public", "manifest.webmanifest");
  assert.ok(fs.existsSync(manifestPath), "public/manifest.webmanifest must exist");

  const indexHtml = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
  assert.match(indexHtml, /\/main\.js/);

  const mainTs = fs.readFileSync(path.join(ROOT, "src", "main.ts"), "utf8");
  assert.match(mainTs, /\.\/generated\/marionette\.client/);
  assert.match(mainTs, /\.\/generated\/marionette\.types/);
  assert.match(mainTs, /visibilitychange/);
  assert.match(mainTs, /window\.addEventListener\("blur"/);
  assert.match(mainTs, /pointerup/);
  assert.match(mainTs, /pointercancel/);
  assert.match(mainTs, /estop/);
  assert.match(indexHtml, /endpoint-select/);
  assert.match(indexHtml, /vision-preview/);
  assert.match(mainTs, /\/vision\/preview\.svg/);
  assert.match(mainTs, /switchEndpoint/);
});
