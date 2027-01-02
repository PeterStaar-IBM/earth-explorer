// The results of an analysis in Jobs: values in words, and a decision that names what was on screen.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const library = require("../../src/frontend/renderer/panels/library-panel.js");
Object.assign(globalThis, { METADATA_FIELDS: library.METADATA_FIELDS, authorName: library.authorName });
const { createAnalysisResults, resultValue, resultsLine, reviewOf } = require("../../src/frontend/renderer/panels/analysis-results.js");
const { endText } = require("../../src/frontend/renderer/job-card.js");

test("values are shown in words, and a list says how long it is", () => {
  assert.equal(resultValue("year", 2006), "2006");
  assert.equal(resultValue("journal", null), "nothing");
  assert.equal(resultValue("data:3", JSON.stringify([["name", "latitude"], ["Well 1", "18.0"]])), "1 row: name, latitude");
  assert.equal(resultValue("keywords", ["chalk", "marl"]), "chalk; marl");
  assert.equal(resultValue("authors", [{ last_name: "Müller", first_name: "Anna", affiliations: ["ETH Zurich"], corresponding: true }, { last_name: "Smith" }]),
    "Anna Müller (ETH Zurich; corresponding), Smith");
  assert.equal(resultValue("references", ["A", "B", "C"], 48), "A\nB\nC\nand 45 more");
});

test("the counts of a job, also at its end in the chat", () => {
  const results = { revision: 3, states: { pending: 2, saved: 24 }, documents_to_review: 1 };
  assert.equal(resultsLine(results), "2 to review · 24 saved");
  assert.equal(resultsLine({ states: { saved: 24, kept: 3 } }), "24 saved · 3 kept what was there");
  assert.equal(endText({
    number: 5, state: "done", title: "Extract · Papers", started: "2026-12-29T10:00:00Z", look_first: true, counts: { done: 3 },
    progress: { unit: "steps", documents: { done: 3, total: 3 }, results },
  }), "Extract · Papers: 3 of 3 documents done. 2 results wait for your review.");
});

test("a decision names the revision on screen, and each click has its own ID", () => {
  const first = reviewOf({ revision: 7 }, ["a", "b"]);
  assert.deepEqual([first.revision, first.changes], [7, ["a", "b"]]);
  assert.match(first.action_id, /^[0-9a-f-]{36}$/);
  assert.notEqual(first.action_id, reviewOf({ revision: 7 }, ["a", "b"]).action_id);
});

test("nothing is asked for while the job runs, or without results", () => {
  const node = () => ({ append() {}, replaceChildren() {}, querySelector: () => null });
  globalThis.document = { createElement: node };
  const asked = [];
  const view = createAnalysisResults({ call: async (...args) => asked.push(args), onOpenDocument() {}, onDecided() {} });
  view.show({ number: 1, state: "running", progress: { results: { revision: 1, states: {} } } });
  view.show({ number: 1, state: "done", progress: { results: null } });
  view.show({ number: 1, state: "done" });
  assert.deepEqual([asked, view.element.hidden], [[], true]);
  delete globalThis.document;
});

test("results that stay in the job: labels, rows and what is printed", () => {
  const { keptLine, cellsOf } = require("../../src/frontend/renderer/panels/analysis-results.js");
  assert.equal(keptLine({ labels: ["model", "benchmark"], results: { found: 1 } }), "model · benchmark");
  assert.equal(keptLine({ results: { found: 12, rejected: 1 } }), "12 rows · 1 left out");
  assert.equal(keptLine({ results: { found: 1 } }), "1 row");
  assert.equal(keptLine({ results: { none_found: 1 } }), "nothing found");
  const cells = cellsOf({ found: [
    { value: { column: "Score", value: null, printed: "<50", note: "printed as <50" }, evidence: [] },
    { value: { column: "Open", value: false, printed: "closed", note: null }, evidence: [] },
    { value: { column: "Pages", value: 0, printed: "0", note: null }, evidence: [] }] });
  assert.deepEqual([...cells].map(([name, { text }]) => [name, text]), [["Score", "<50"], ["Open", "no"], ["Pages", "0"]]);
});

test("pictures and tables without a description are named by their numbers", () => {
  const { leftOut } = require("../../src/frontend/renderer/panels/analysis-results.js");
  assert.equal(leftOut({ saved_version: 2 }), "");
  assert.equal(leftOut({ missing_images: [2, 7], unreadable_images: [3], long_tables: [1] }),
    "Left out: pictures 2, 7, without an image in the file; picture 3, with an image that can't be read; table 1, too long to read.");
});

test("the contents before and after: only what holds counts", () => {
  const { levelRows } = require("../../src/frontend/renderer/panels/analysis-results.js");
  const heading = (number, level, change) => ({ heading: number, text: `H${number}`, level, page: 1, ...(change ? { change } : {}) });
  const rows = levelRows([heading(1, 1), heading(2, 2, { level: 3, state: "saved" }), heading(3, 2, { level: 3, state: "undone" }),
    heading(4, 2, { level: 4, state: "pending" }), heading(5, 2, { level: 4, state: "rejected" })]);
  assert.deepEqual(rows.map(({ after, changed }) => [after, changed]), [[1, false], [3, true], [2, true], [4, true], [2, true]]);
});

// A small page, enough for the results of a document.
function smallPage() {
  const node = (tag) => {
    const each = {
      tag, className: "", children: [], dataset: {}, style: {}, attributes: {}, listeners: {}, hidden: false, disabled: false, checked: false,
      append: (...items) => each.children.push(...items),
      replaceChildren: (...items) => { each.children = items; },
      setAttribute: (name, value) => { each.attributes[name] = value; },
      addEventListener: (name, act) => { each.listeners[name] = act; },
      click: () => each.listeners.click(),
      remove() {},
      get textContent() { return each.children.map((child) => (typeof child === "object" ? child.textContent : String(child))).join(""); },
      set textContent(text) { each.children = [text]; },
      all: () => each.children.flatMap((child) => (typeof child === "object" ? [child, ...child.all()] : [])),
      querySelectorAll: (wanted) => each.all().filter((child) => (wanted === "input[data-change]" ? child.dataset.change
        : wanted.startsWith(".") ? child.className.split(" ").includes(wanted.slice(1)) : wanted.split(", ").includes(child.tag))),
      querySelector: (wanted) => each.querySelectorAll(wanted)[0] ?? null,
    };
    return each;
  };
  globalThis.document = { createElement: node };
  globalThis.Option = function Option(text) { return Object.assign(node("option"), { children: [text] }); };
}

const tick = () => new Promise((resolve) => { setImmediate(resolve); });

test("the rest of a long document is shown below, and what was chosen stays chosen", async () => {
  smallPage();
  const change = (place) => ({ id: `c${place}`, field: `keywords${place}`, state: "pending", before: null, after: `value ${place}`, found: [], actions: [] });
  const page = (changes, more, next) => ({ revision: 4, counts: { states: { pending: 5 } }, has_more: false, next_cursor: null, documents: [
    { ordinal: 1, asset: "3f0c1a2b_v1", title: "A", version: 1, available: true, notes: {}, changes, more, next }] });
  const asked = [];
  let stale = false;
  const call = async (_name, ...args) => {
    asked.push(args);
    const cursor = args[2];
    if (cursor && stale) {
      throw new Error("The results of this document changed since.");
    }
    return cursor === "4:1:4:pending" ? page([change(5)], 0, null) : cursor === "4:1:2:pending" ? page([change(3), change(4)], 1, "4:1:4:pending")
      : page([change(1), change(2)], 3, "4:1:2:pending");
  };
  const view = createAnalysisResults({ call, onOpenDocument() {}, onDecided() {} });
  view.show({ number: 1, state: "done", progress: { results: { revision: 4, states: { pending: 5 } } } });
  await tick();
  const marks = () => view.element.querySelectorAll("input[data-change]");
  const further = () => view.element.querySelectorAll("button").find((each) => /^Show \d+ of/.test(each.textContent));
  assert.deepEqual([marks().length, further().textContent], [2, "Show 2 of 3 more"]);
  marks()[0].checked = true;
  marks()[0].listeners.change();
  further().click();
  await tick();
  assert.deepEqual([marks().length, further().textContent, marks()[0].checked], [4, "Show 1 of 1 more", true]);
  assert.ok(view.element.querySelectorAll("button").some((each) => each.textContent === "Accept 1"));
  stale = true;
  further().click();
  await tick();
  await tick();
  assert.deepEqual([marks().length, view.element.querySelector(".result-message").textContent], [2, "The results of this document changed since."]);
  stale = false;
  further().click();
  await tick();
  further().click();
  await tick();
  assert.deepEqual([marks().length, view.element.querySelectorAll("button").find((each) => /^Show 0 of/.test(each.textContent)).hidden], [5, true]);
  assert.deepEqual(asked.at(-1), [1, "pending", "4:1:4:pending", null]);
  delete globalThis.document;
  delete globalThis.Option;
});

test("more rows go below those in the same table", async () => {
  smallPage();
  const row = (place) => ({ id: `r${place}`, field: `row:${place}`, state: "found", found: [{ value: { column: "Score", value: place, printed: String(place) }, evidence: [] }], actions: [] });
  const page = (changes, more, next) => ({ revision: 1, counts: { states: { found: 3 } }, has_more: false, next_cursor: null, documents: [
    { ordinal: 1, asset: "3f0c1a2b_v1", title: "A", version: 1, available: true, notes: {}, changes, more, next }] });
  const view = createAnalysisResults({ call: async (_name, _job, _state, cursor) => (cursor ? page([row(3)], 0, null) : page([row(1), row(2)], 1, "1:1:2:")),
    onOpenDocument() {}, onDecided() {} });
  view.show({ number: 1, state: "done", overview: {}, progress: { results: { revision: 1, states: { found: 3 } } } });
  await tick();
  view.element.querySelectorAll("button").find((each) => /^Show 1 of 1/.test(each.textContent)).click();
  await tick();
  assert.equal(view.element.querySelectorAll("table").length, 1);
  assert.deepEqual(view.element.querySelectorAll("tr").filter((each) => each.className === "found").map((each) => each.children[0].textContent.trim()), ["1", "2", "3"]);
  delete globalThis.document;
  delete globalThis.Option;
});
