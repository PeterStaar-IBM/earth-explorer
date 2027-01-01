// A task that an agent does by itself, in the chat and in Jobs: how it ended, its buttons and its session.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { countedLines, createJobCard, endText, retryLabel } = require("../../src/frontend/renderer/job-card.js");
const { sessionLine } = require("../../src/frontend/renderer/panels/job-session.js");

const MADE = { outcome: "published", table: "3f0c1a2b_v1", title: "Plants", available: true, id: "3f0c1a2b", version: 1, note: "Volunteers map these.",
  regions: [{ region: "Iceland", places: 1 }, { region: "Italy", places: 1200 }] };
const job = (more) => ({ number: 7, kind: "agent_task", kind_title: "Investigate", title: "Compare regions · plants", started: "2027-01-01T10:00:00Z", look_first: true, state: "done",
  counts: {}, overview: { lines: [], made: MADE }, ...more });

test("the end of a task says what it made, or why it made nothing", () => {
  assert.equal(endText(job()), "The table “Plants” is ready: 1 place in Iceland, 1,200 in Italy. Volunteers map these.");
  assert.match(endText(job({ overview: { made: { outcome: "no_results", regions: [] } } })), /nothing was found, so no table was made/);
  assert.match(endText(job({ state: "failed", overview: {} })), /could not be finished.*\/jobs show 7/);
  assert.equal(endText(job({ state: "stopped", message: "Overpass is off.", overview: {} })), "Job #7 stopped. Overpass is off. /jobs resume 7 goes on with what is left.");
  assert.match(endText(job({ state: "dry_run", started: null })), /nothing was sent/);
  assert.deepEqual(countedLines({ regions: [{ region: "Iceland", counted: ["OpenStreetMap with power=plant", "“Mine”"] }, { region: "Italy" }] }),
    ["Iceland: OpenStreetMap with power=plant; and “Mine”"]);
  assert.equal(retryLabel({ task: true, calls: 3 }), "Retry · up to 3 requests");
  assert.equal(retryLabel({ task: true, calls: 0 }), "Retry · no new requests");
});

test("the table opens, or goes on the globe, only after a click", async () => {
  const buttons = new Map();
  const node = () => {
    const made = { classList: { add() {} }, append() {}, replaceChildren() {}, addEventListener: (_name, run) => { made.click = run; } };
    return made;
  };
  globalThis.document = { createElement: node, hasFocus: () => true };
  const make = globalThis.document.createElement;
  globalThis.document.createElement = (tag) => {
    const made = make(tag);
    if (tag === "button") {
      made.append = (text) => buttons.set(text, made);
    }
    return made;
  };
  const done = [];
  const card = createJobCard({ bubble: node(), number: 7, onShow() {}, onOpen: (reference, kind) => done.push(["open", reference, kind]),
    onGlobe: (reference) => done.push(["globe", reference]), record: async (entry) => done.push([entry.type, entry.id].filter(Boolean)),
    call: async (method) => (method === "job" ? job() : { items: [], has_more: false }) });
  await new Promise((resolve) => setTimeout(resolve, 20));
  card.stop();
  assert.deepEqual(done, [["app"], ["asset", "3f0c1a2b"]]);
  buttons.get("Open table").click();
  buttons.get("Show on the globe").click();
  assert.deepEqual(done.slice(2), [["open", "3f0c1a2b_v1", "table"], ["globe", "3f0c1a2b_v1"]]);
  delete globalThis.document;
});

test("its session shows the tools and the lookups", () => {
  assert.equal(sessionLine({ type: "tool", name: "find_features", arguments: "{}", worked: true, result: {} }).title, "find_features answered");
  assert.equal(sessionLine({ type: "tool", name: "x", arguments: "{}", worked: false, result: { error: "No." } }).title, "x did not work: No.");
  assert.equal(sessionLine({ type: "lookup", service: "Overpass", outcome: "failed", status: 504, asked: {} }).title, "Looked up at Overpass: failed (504)");
  assert.equal(sessionLine({ type: "made", table: "3f0c1a2b_v1", title: "Plants", regions: [] }).title, "Made the table “Plants” (3f0c1a2b_v1)");
  assert.equal(sessionLine({ type: "answer", call: 1, text: "", seconds: 1, tool_calls: [{ id: "a" }] }).texts.at(-1)[0], "tools");
});
