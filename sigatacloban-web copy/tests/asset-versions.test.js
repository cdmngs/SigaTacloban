import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");

test("HTML and JavaScript asset URLs use the shared cache version", () => {
  const result = spawnSync(process.execPath, ["scripts/version-assets.mjs", "--check"], {
    cwd: webRoot,
    encoding: "utf8",
  });
  assert.equal(result.status, 0, result.stderr || result.stdout);
});
