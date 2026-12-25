const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const { dataHome } = require("../../src/frontend/main/backend-process");

test("the data is in .local, or in the absolute folder of EARTH_EXPLORER_HOME", (t) => {
  const saved = process.env.EARTH_EXPLORER_HOME;
  t.after(() => {
    if (saved === undefined) {
      delete process.env.EARTH_EXPLORER_HOME;
    } else {
      process.env.EARTH_EXPLORER_HOME = saved;
    }
  });
  const root = path.join(path.sep, "work", "earth-explorer");

  delete process.env.EARTH_EXPLORER_HOME;
  assert.equal(dataHome(root), path.join(root, ".local"));
  process.env.EARTH_EXPLORER_HOME = "  ";
  assert.equal(dataHome(root), path.join(root, ".local"));
  process.env.EARTH_EXPLORER_HOME = path.join(path.sep, "data", "explorer", "..", "earth");
  assert.equal(dataHome(root), path.join(path.sep, "data", "earth"));
  process.env.EARTH_EXPLORER_HOME = "data/earth";
  assert.throws(() => dataHome(root), /must be an absolute path/);
});
