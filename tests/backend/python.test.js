const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const path = require("node:path");
const test = require("node:test");

// The tests of the backend that need no running backend, written in Python: see tests/backend/test_*.py.
test("backend tests in Python", () => {
  const project = path.resolve(__dirname, "..", "..", "src", "backend");
  const uv = process.platform === "win32" ? "uv.exe" : "uv";
  const result = spawnSync(
    uv, ["run", "--project", project, "--no-sync", "python", "-B", "-m", "unittest", "discover", "-s", __dirname],
    { cwd: project, encoding: "utf8", env: { ...process.env, EARTH_EXPLORER_HOME: "" } },
  );
  assert.equal(result.status, 0, `${result.stdout}\n${result.stderr}`);
  assert.match(result.stderr, /^OK/m);
});
