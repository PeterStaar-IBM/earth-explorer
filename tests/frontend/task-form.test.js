// The form in Jobs for a comparison of regions: who can do it, and what it asks for.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { agentsFor, taskRequest } = require("../../src/frontend/renderer/panels/task-form.js");

const TASK = { name: "compare_regions", regions: [2, 4], agents: [
  { id: "general", needs_table: true, looks_up: [], problem: null }, { id: "geo", needs_table: false, looks_up: ["Overpass"], problem: null }] };
const GIVEN = { subject: " plants ", regions: "Iceland\n\n Tuscany, Italy \n" };
const ids = (choices, task = TASK) => agentsFor(task, choices).map(({ id }) => id);

test("who can do it follows from the table, the lookups and what is on", () => {
  assert.deepEqual(ids({ table: "", noLookups: false }), ["geo"]);
  assert.deepEqual(ids({ table: "3f0c1a2b_v1", noLookups: false }), ["general", "geo"]);
  assert.deepEqual(ids({ table: "3f0c1a2b_v1", noLookups: true }), ["general"]);
  assert.deepEqual(ids({ table: "", noLookups: true }), []);
  const off = { ...TASK, agents: [TASK.agents[0], { ...TASK.agents[1], problem: "Overpass is off in /services." }] };
  assert.deepEqual(ids({ table: "3f0c1a2b_v1", noLookups: false }, off), ["general"]);
});

test("the request has the agent only when there was a choice", () => {
  assert.deepEqual(taskRequest(TASK, { ...GIVEN, agent: "geo" }), { task: "compare_regions", subject: "plants", regions: ["Iceland", "Tuscany, Italy"] });
  assert.deepEqual(taskRequest(TASK, { ...GIVEN, table: "3f0c1a2b_v1", agent: "geo", title: "Mine", dryRun: true }), {
    task: "compare_regions", subject: "plants", regions: ["Iceland", "Tuscany, Italy"], table: "3f0c1a2b_v1", title: "Mine", agent: "geo", dry_run: true });
  assert.deepEqual(taskRequest(TASK, { ...GIVEN, table: "3f0c1a2b_v1", agent: "geo", noLookups: true }).agent, undefined);
  assert.throws(() => taskRequest(TASK, { ...GIVEN, regions: "Iceland" }), /2 to 4 regions/);
  assert.throws(() => taskRequest(TASK, { ...GIVEN, subject: " " }), /what to compare/);
});
