const assert = require("node:assert/strict");
const { test } = require("node:test");
const { openDetail, closeDetail, goBack, modelFacts } = require("../../src/frontend/renderer/detail-view.js");

function fakeView() {
  const classes = new Set();
  return { scrollTop: 40, classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name),
    contains: (name) => classes.has(name) } };
}

test("every view goes back the same way from a detail, and only from one", () => {
  const view = fakeView();
  let back = 0;
  assert.equal(goBack(view), false);
  openDetail(view, () => {
    back += 1;
    closeDetail(view);
  });
  assert.equal(view.scrollTop, 0);
  // A detail drawn again, such as a running job, stays where it was scrolled to.
  view.scrollTop = 120;
  openDetail(view, () => closeDetail(view));
  assert.equal(view.scrollTop, 120);
  assert.equal(goBack(view), true);
  assert.equal(goBack(view), false);
  assert.equal(goBack(null), false);
  assert.equal(back, 0);
});

test("a model shows what its server says about it, in short parts", () => {
  assert.deepEqual(modelFacts({ parameters: "56.8B", quantization: "nvfp4", runner: "mlx", context: 1048576, temperature: "1" }),
    ["56.8B nvfp4 (MLX)", "context 1M", "temperature 1"]);
  assert.deepEqual(modelFacts({ parameters: "8B", quantization: "Q4_K_S", runner: "gguf", context: 128000 }),
    ["8B Q4_K_S (GGUF)", "context 128K"]);
  assert.deepEqual(modelFacts({ context: 4000001 }), ["context 4,000,001"]);
  assert.deepEqual(modelFacts({ context: 32768 }), ["context 32K"]);
  assert.deepEqual(modelFacts(undefined), []);
});
