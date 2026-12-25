const assert = require("node:assert/strict");
const { test } = require("node:test");
const { cellText, editText } = require("../../src/frontend/renderer/table-view");

test("cells show coordinates, yes and no, and tags as text", () => {
  assert.equal(cellText({ latitude: 46.54, longitude: 10.13 }), "46.54, 10.13");
  assert.deepEqual([true, false, null, 3].map(cellText), ["yes", "no", "", "3"]);
  assert.equal(cellText({ amenity: "hospital", beds: "40" }), "amenity=hospital, beds=40");
});

test("values become the text of their inputs while editing", () => {
  assert.equal(editText("timestamp", "2026-12-18 14:30:00"), "2026-12-18T14:30");
  assert.deepEqual([editText("boolean", false), editText("boolean", true)], ["false", "true"]);
  assert.equal(editText("coordinate", { latitude: 46.5, longitude: 10.1 }), "46.5, 10.1");
  assert.equal(editText("number", null), "");
});
