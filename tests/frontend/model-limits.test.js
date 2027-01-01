const assert = require("node:assert/strict");
const { test } = require("node:test");
const { limitParts } = require("../../src/frontend/renderer/panels/model-panel");

test("a model shows what is set and what is loaded, and nothing that nobody knows", () => {
  assert.deepEqual(limitParts({ configured: 131072, loaded: 8192, output: 2048 }),
    ["loaded with 8,192 tokens", "limit 131,072 tokens", "writes at most 2,048"]);
  assert.deepEqual(limitParts({ configured: null, loaded: null, output: null, context: null }), []);
  assert.deepEqual(limitParts(), []);
});
