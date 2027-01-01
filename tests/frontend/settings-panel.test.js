const assert = require("node:assert/strict");
const { test } = require("node:test");
const { activityLines, settingValue } = require("../../src/frontend/renderer/panels/settings-panel.js");

test("the settings say what runs now, and why work waits", () => {
  const activity = {
    agents: { active: 50, limit: 50 }, threads: { active: 1, limit: 4 }, conversions: 1,
    servers: [{ name: "Gateway", active: 49, limit: 50 }, { name: "Ollama", active: 1, limit: 1 }],
    waiting: [{ job: 12, reason: "All 50 concurrent model tasks are busy." }],
  };
  assert.deepEqual(activityLines(activity), [
    "Model tasks: 50 of 50", "Threads: 1 of 4", "Conversions: 1", "Gateway: 49 of 50 at the same time",
    "Ollama: 1 of 1 at the same time", "Job #12 has work that waits. All 50 concurrent model tasks are busy.",
  ]);
  // A limit that was lowered: what runs goes on.
  const lowered = { agents: { active: 30, limit: 5 }, threads: { active: 0, limit: 2 }, conversions: 0, servers: [], waiting: [] };
  assert.deepEqual(activityLines(lowered), ["Model tasks: 30 of 5, fewer as they finish", "Threads: 0 of 2"]);
});

test("an empty field is the default, and the backend checks the rest", () => {
  assert.equal(settingValue(" "), null);
  assert.equal(settingValue("50"), 50);
  assert.equal(settingValue("2.5"), 2.5);
});
