const assert = require("node:assert/strict");
const { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { startBackend } = require("../../src/frontend/main/backend-process");

test("threads, agents and the models of tasks are saved and count at once", { timeout: 30_000 }, async (t) => {
  const directory = mkdtempSync(path.join(tmpdir(), "earth-explorer-settings-"));
  const file = path.join(directory, "config", "app.yaml");
  mkdirSync(path.dirname(file));
  writeFileSync(file, "# Mine\nagents: 40\n");
  writeFileSync(path.join(directory, "config", "models.yaml"),
    "models:\n  - name: Gateway\n    url: http://127.0.0.1:9/v1\n    model: small\n");
  Object.assign(process.env, {
    EARTH_EXPLORER_HOME: directory, EARTH_EXPLORER_OLLAMA_URL: "", EARTH_EXPLORER_LM_STUDIO_URL: "",
  });
  const backend = startBackend(path.resolve(__dirname, "..", ".."));
  t.after(async () => {
    await backend.stop();
    rmSync(directory, { recursive: true, force: true });
  });

  const first = await backend.settings();
  assert.equal(first.settings.agents, 40);
  assert.equal(first.settings.threads, first.default.threads);
  assert.equal(first.activity.agents.active, 0);
  const saved = await backend.saveSettings({ threads: 3, agents: 50 });
  assert.deepEqual(saved.settings, { threads: 3, agents: 50 });
  assert.match(readFileSync(file, "utf8"), /# Mine/);
  // The runner takes them over by itself.
  const deadline = Date.now() + 5000;
  let limits;
  do {
    const { agents, threads } = (await backend.settings()).activity;
    limits = [threads.limit, agents.limit];
  } while (limits[1] !== 50 && Date.now() < deadline);
  assert.deepEqual(limits, [3, 50]);
  await assert.rejects(backend.saveSettings({ agents: 0 }), /agents must be a whole number from 1 to 1000/);
  // A mistake by hand is told, and the jobs keep what they had.
  writeFileSync(file, "agents: many\n");
  const wrong = await backend.settings();
  assert.match(wrong.problem, /agents must be a whole number/);
  assert.equal(wrong.settings.agents, 50);

  const chosen = await backend.setTask("name_jobs", null, "Gateway");
  assert.deepEqual(chosen.tasks.map(({ task, model, missing }) => [task, model, missing]),
    [["default", null, false], ["name_jobs", "Gateway", false], ["extract_metadata", null, false],
      ["classify_types", null, false], ["classify", null, false], ["extract", null, false], ["gather_metrics", null, false], ["summarize", null, false], ["summarize", null, false],
      ["classify_pictures", null, false], ["describe_pictures", null, false], ["describe_tables", null, false], ["repair_headings", null, false],
      ["locate_maps", null, false], ["read_charts", null, false],
      ["compare_regions", null, false]]);
  const changed = await backend.saveServer("Gateway", { name: "Mine", url: "http://127.0.0.1:9/v1", model: "small", parallel: 3 });
  assert.equal(changed.servers[0].parallel, 3);
  assert.equal(changed.tasks[1].model, "Mine");
  await assert.rejects(backend.setTask("name_jobs", null, "Gone"), /no longer available/);
  assert.equal((await backend.setTask("name_jobs", null, null)).tasks[1].model, null);
});
