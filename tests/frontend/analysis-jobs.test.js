// Jobs that ask a model about documents, in the chat and in Jobs: their numbers, the overview before Start, and Retry.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { jobLine, progressOf } = require("../../src/frontend/renderer/panels/job-panel.js");
const { createJobCard, endText, gapLabel, madeText, noteOverview, retryLabel, sawOverview } = require("../../src/frontend/renderer/job-card.js");
const { analysisRequest } = require("../../src/frontend/renderer/panels/analysis-form.js");

const job = (changes = {}, progress = {}) => ({
  number: 5, state: "running", title: "Extract references · Basins", kind_title: "Analyse documents", started: "2026-12-29T10:00:00Z",
  total: 27, items_name: ["document", "documents"], counts: { done: 17, failed: 2, running: 4, waiting: 4 }, look_first: true,
  seconds_left: 360, revision: 1,
  progress: {
    unit: "steps", run_revision: 1, done: 103, total: 147, documents: { done: 19, total: 27, skipped: 1 }, seconds_left: 360,
    stages: [
      { stage: "read", title: "Reading references", unit: ["window", "windows"], done: 84, total: 120, seconds_left: null },
      { stage: "finish", title: "Finishing", unit: ["document", "documents"], done: 19, total: 27, seconds_left: null }],
    current: [{ name: "Example paper", label: "window 3" }, { name: "Another", label: "" }], active: 4, wait_reason: null, ...progress,
  }, ...changes,
});

test("a job in steps shows its bar by steps, and its stage, documents and time in words", () => {
  assert.deepEqual(progressOf(job()), {
    value: 103, max: 147, text: "Reading references · 84 of 120 windows · 19 of 27 documents · 2 failed · about 6 min left",
    current: "Now: Example paper (window 3), Another and 2 more",
  });
  assert.equal(jobLine(job()), "#5 · Extract references · Basins · " + progressOf(job()).text);
  assert.match(progressOf(job({ seconds_left: null })).text, /estimating the time$/);
  assert.match(progressOf(job({ seconds_left: null }, { wait_reason: "All 16 concurrent model tasks are busy." })).text, /2 failed · All 16 concurrent model tasks are busy$/);
  assert.match(progressOf(job({ seconds_left: 80 }, { wait_reason: "Gateway asked to wait 20 s.", run_revision: 2 })).text,
    /^Run 2 · .* · about 80 s left · Gateway asked to wait 20 s$/);
  const known = [{ ...job().progress.stages[0], seconds_left: 180 }, job().progress.stages[1]];
  assert.match(progressOf(job({ seconds_left: null }, { stages: known })).text, /about 3 min left of reading references, the rest is not known yet$/);
  // Nothing to do: no division by zero, and no full bar.
  const empty = progressOf(job({ state: "done", counts: {} }, { done: 0, total: 0, documents: { done: 0, total: 0 }, stages: [], current: [], active: 0 }));
  assert.deepEqual([empty.value, empty.max, empty.text], [0, 1, "0 of 0 documents"]);
});

test("the end of the job says what happened, and never that files were added", () => {
  const ended = (state, counts, more = {}) => endText(job({ state, counts, ...more }));
  assert.equal(ended("done", { done: 27 }), "Extract references · Basins: 27 of 27 documents done.");
  assert.equal(ended("done_with_errors", { done: 24, failed: 2, skipped: 1 }),
    "Extract references · Basins: 24 of 27 documents done, 2 failed, 1 left out. /jobs show 5 says why.");
  assert.equal(ended("stopped", { done: 3, stopped: 24 }, { message: "Gateway could not be reached." }),
    "Job #5 stopped: 3 of 27 documents done. Gateway could not be reached. /jobs resume 5 goes on.");
  assert.equal(endText({ ...job(), state: "dry_run", started: null }), "Dry run #5: nothing was sent or changed.");
  assert.match(endText({ ...job(), state: "done", started: null, message: "Nothing to do." }), /there is nothing to read/);
});

test("Retry says what it approves", () => {
  assert.equal(retryLabel({ documents: 3, calls: 24 }), "Retry 3 documents · up to 24 requests");
  assert.equal(retryLabel({ documents: 1, calls: 0 }), "Retry 1 document · no new requests");
});

test("an overview counts as seen only in the revision that was on screen", () => {
  const waiting = job({ state: "waiting_for_start", number: 77 });
  assert.equal(sawOverview(waiting), false);
  noteOverview(waiting);
  assert.equal(sawOverview(waiting), true);
  assert.equal(sawOverview({ ...waiting, revision: 2 }), false);
});

test("the form asks for exactly one scope", () => {
  assert.deepEqual(analysisRequest({ operation: "x", scope: "library" }), { operation: "x", scope: { library: true }, options: {} });
  assert.deepEqual(analysisRequest({ operation: "x", scope: "documents", documents: "3f0c1a2b_v1, 9ab4c2d1\n", dryRun: true }).scope,
    { documents: ["3f0c1a2b_v1", "9ab4c2d1"] });
  assert.deepEqual(analysisRequest({ operation: "x", scope: "33333333-3333-4333-8333-333333333333" }).scope,
    { collection_id: "33333333-3333-4333-8333-333333333333" });
  assert.throws(() => analysisRequest({ operation: "x", scope: "documents", documents: " " }), /Give the documents/);
  const some = { operation: "x", scope: "documents", documents: "3f0c1a2b", parts: "picture", numbers: "4, 1 4" };
  assert.deepEqual(analysisRequest(some).parts, { kind: "picture", numbers: [4, 1] });
  assert.equal("parts" in analysisRequest({ ...some, numbers: " " }), false);
  assert.equal("parts" in analysisRequest({ ...some, scope: "library" }), false);
  assert.throws(() => analysisRequest({ ...some, numbers: "four" }), /numbers of the pictures/);
  assert.throws(() => analysisRequest({ ...some, documents: "3f0c1a2b 9ab4c2d1" }), /one document/);
});

// The sessions under the card have their own tests (job-session.test.js).
globalThis.createSessionList = () => ({ element: "sessions", show() {} });

test("Retry in the chat approves what its button says, and the card follows the new run", async () => {
  globalThis.document = { createElement: fakeNode, hasFocus: () => true };
  globalThis.progressBlock = () => fakeNode();
  const offer = { documents: 2, calls: 8, run_revision: 1 };
  const sent = [];
  const bubble = fakeNode();
  const card = createJobCard({
    bubble, number: 5, restored: true, onShow() {}, record() {},
    call: async (method, ...args) => {
      if (method === "changeJob") {
        sent.push(args);
        return {};
      }
      return sent.length ? job() : job({ state: "done_with_errors", counts: { done: 25, failed: 2 }, retry: offer });
    },
  });
  await tick();
  buttons(bubble).find((each) => words(each).includes("Retry 2 documents · up to 8 requests")).onclick();
  await tick();
  assert.deepEqual(sent, [["retry", 5, 1, null, null, offer]]);
  assert.match(words(bubble), /running/);
  card.stop();
});

function fakeNode() {
  const node = {
    children: [], classList: { add() {}, remove() {}, toggle() {} }, addEventListener(name, run) { node[`on${name}`] = run; }, setAttribute() {},
    append(...items) { node.children.push(...items); }, replaceChildren(...items) { node.children = items; },
  };
  return node;
}

const words = (node) => (typeof node === "string" ? node : [node.textContent ?? "", ...(node.children ?? []).map(words)].join(" "));
const buttons = (node) => (typeof node === "string" ? [] : [...(node.type === "button" ? [node] : []), ...(node.children ?? []).flatMap(buttons)]);
const tick = (ms = 5) => new Promise((resolve) => setTimeout(resolve, ms));

test("a restored card finds its job again, without a new entry; and follows it when it goes on", async () => {
  globalThis.document = { createElement: fakeNode, hasFocus: () => true };
  globalThis.progressBlock = () => fakeNode();
  const recorded = [];
  let state = "stopped";
  const bubble = fakeNode();
  const card = createJobCard({
    bubble, number: 5, restored: true, onShow() {}, record: (entry) => recorded.push(entry.text),
    call: async (method) => (method === "job" ? job({ state, counts: { done: 27 } }) : { items: [], has_more: false }),
  });
  await tick();
  assert.match(words(bubble), /stopped/);
  assert.deepEqual(recorded, []);
  state = "running";
  await card.follow();
  state = "done";
  await card.follow();
  assert.deepEqual(recorded, ["Extract references · Basins: 27 of 27 documents done."]);
  assert.ok(!buttons(bubble).some((each) => words(each).includes("Library")));
  card.stop();
});

test("the overview in the chat is what Start sends, and a poll that fails is not the end", async () => {
  const sent = [];
  let fail = true;
  const bubble = fakeNode();
  const card = createJobCard({
    bubble, number: 5, onShow() {}, record() {},
    call: async (method, ...args) => {
      if (method === "changeJob") {
        sent.push(args);
        return {};
      }
      if (fail) {
        throw new Error("The request failed.");
      }
      return job({ state: "waiting_for_start", revision: 3, overview: { lines: ["27 documents of the collection."] } });
    },
  });
  await tick();
  assert.match(words(bubble), /The request failed/);
  fail = false;
  await tick(5100);
  assert.match(words(bubble), /27 documents of the collection/);
  buttons(bubble).find((each) => words(each).trim() === "Start").onclick();
  await tick();
  assert.deepEqual(sent, [["start", 5, 3]]);
  card.stop();
  // Start would be refused: the card says why, and offers a new overview in its place.
  const late = fakeNode();
  const second = createJobCard({ bubble: late, number: 5, onShow() {}, record() {}, call: async (method, ...args) => {
    sent.push(...(method === "changeJob" ? [args] : []));
    return job({ state: "waiting_for_start", revision: 4, overview: { lines: [], stale: "The limits of Gateway changed." } });
  } });
  await tick();
  assert.match(words(late), /The limits of Gateway changed/);
  assert.ok(!buttons(late).some((each) => words(each).trim() === "Start"));
  buttons(late).find((each) => words(each).trim() === "Look again").onclick();
  await tick();
  assert.deepEqual(sent.at(-1), ["look_again", 5, 4]);
  second.stop();
  delete globalThis.document;
  delete globalThis.progressBlock;
});

test("the documents of a job are counted by state, in the order of their marks", () => {
  const { countsByState } = require("../../src/frontend/renderer/panels/job-panel.js");
  assert.deepEqual(countsByState({ waiting: 20, retry_wait: 1, running: 2, done: 3, failed: 1 }),
    [["done", "done", 3], ["running", "in progress", 2], ["waiting", "queued", 21], ["failed", "failed", 1]]);
  assert.deepEqual(countsByState({}), []);
});

test("a job that makes one document says what it made, and what it waits for", () => {
  const output = { kind: "document", title: "Two papers", outcome: "published_with_gaps", notes: { used: 24, none: 1, failed: 2, excluded: 4, left_out: 1 } };
  assert.equal(madeText({ makes: true, output }), "from 24 of 27 documents, 2 could not be read, 1 sentence left out");
  assert.equal(madeText({ makes: false }), null);
  assert.equal(madeText({ makes: true, output: null, gap: null }), "");
  assert.equal(madeText({ makes: true, output: null, gap: { documents: 1 } }),
    "Nothing is written yet: 1 document could not be read. Retry, or write without it.");
  assert.match(madeText({ makes: true, output: { outcome: "no_results", notes: { used: 0, none: 3, failed: 0, left_out: 2 } } }), /could be confirmed/);
  assert.equal(gapLabel({ documents: 2, calls: 24 }), "Write without 2 documents · up to 24 requests");
  assert.equal(retryLabel({ documents: 0, steps: 1, calls: 20 }), "Retry 1 step · up to 20 requests");
  assert.equal(retryLabel({ documents: 2, steps: 1, calls: 0 }), "Retry 2 documents and 1 step · no new requests");
  const ended = (progress) => endText(job({ state: "done_with_errors", counts: { done: 25, failed: 2, needs_review: 3 } }, { makes: true, ...progress }));
  assert.equal(ended({ output }), "The document “Two papers” is ready, from 24 of 27 documents, 2 could not be read, 1 sentence left out.");
  assert.equal(ended({ output: { kind: "table", title: "Models", outcome: "published", notes: { used: 20, none: 7, failed: 0, rows: 679 } } }),
    "The table “Models” is ready: 679 rows from 20 of 27 documents.");
  assert.match(ended({ output: null, gap: { documents: 2 } }), /Nothing is written yet: 2 documents/);
  assert.match(ended({ output: null, gap: null }), /could not be finished\. \/jobs show 5 says why/);
});

test("the card opens the table that the job made, also one from a click", async () => {
  globalThis.document = { createElement: fakeNode, hasFocus: () => true };
  const output = { id: "made", kind: "table", reference: "3f0c1a2b_v1", available: true, title: "Models", version: 1, outcome: "published", notes: { used: 27, none: 0, failed: 0, rows: 3 } };
  for (const [progress, expected] of [
    [{ makes: true, output }, "3f0c1a2b_v1"],
    [{ makes: true, output: { ...output, available: false } }, null],
    [{ results: { states: {}, tables: [{ id: "x", table: "9ab4c2d1_v2", title: "Mine" }] } }, "9ab4c2d1_v2"],
    [{ results: { states: {}, tables: [] } }, null],
  ]) {
    const opened = [];
    const bubble = fakeNode();
    const card = createJobCard({
      bubble, number: 5, restored: true, onShow() {}, record() {}, onOpen: (...what) => opened.push(what),
      call: async () => job({ state: "done", counts: { done: 27 } }, progress),
    });
    await tick();
    assert.match(words(bubble), /sessions/);
    buttons(bubble).find((each) => words(each).includes("Open table"))?.onclick();
    assert.deepEqual(opened, expected ? [[expected, "table"]] : []);
    card.stop();
  }
  delete globalThis.document;
});

test("the form can go on with the results of an earlier job", () => {
  assert.deepEqual(analysisRequest({ operation: "summarize", scope: "results", documents: " #12 " }).scope, { results: { job: 12 } });
  assert.throws(() => analysisRequest({ operation: "summarize", scope: "results", documents: "twelve" }), /number of the job/);
});

test("the card of a job that waits for a decision writes without what failed, and what it makes is in the session", async () => {
  globalThis.document = { createElement: fakeNode, hasFocus: () => true };
  globalThis.progressBlock = () => fakeNode();
  const gap = { documents: 1, calls: 24, run_revision: 1 };
  const output = { id: "made", kind: "document", title: "Facts", version: 1, outcome: "published_with_gaps", notes: { used: 26, none: 0, failed: 1 } };
  const sent = [];
  const recorded = [];
  const bubble = fakeNode();
  const card = createJobCard({
    bubble, number: 5, onShow() {}, onEnd() {}, record: async (entry) => recorded.push(entry),
    call: async (method, ...args) => {
      if (method === "changeJob") {
        sent.push(args);
        return {};
      }
      if (method !== "job") {
        return { items: [], has_more: false };
      }
      return job({ state: "done_with_errors", counts: { done: 26, failed: 1 } }, { makes: true, ...(sent.length ? { output } : { gap }) });
    },
  });
  await tick();
  buttons(bubble).find((each) => words(each).includes("Write without 1 document · up to 24 requests")).onclick();
  await tick();
  assert.deepEqual(sent, [["write_without", 5, 1, null, null, gap]]);
  assert.match(words(bubble), /The document “Facts” is ready, from 26 of 27 documents, 1 could not be read/);
  assert.deepEqual(recorded.filter(({ type }) => type === "asset"), [
    { type: "asset", action: "created", id: "made", version: 1, title: "Facts", document: true }]);
  card.stop();
});
