// What is open left of the chat (screen-context.js; plan of the chat's screen context, §7 step 2).
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { SCREEN_VIEWS, VERSION, createScreen } = require("../../src/frontend/renderer/screen-context.js");
const { libraryScreen } = require("../../src/frontend/renderer/panels/library-panel.js");
const { assetScreen } = require("../../src/frontend/renderer/panels/asset-panel.js");

const renderer = path.join(__dirname, "..", "..", "src", "frontend", "renderer");
const every = (provider) => Object.fromEntries(SCREEN_VIEWS.map((view) => [view, provider]));

test("every view in index.html has a provider, and only those", () => {
  const html = readFileSync(path.join(renderer, "index.html"), "utf8");
  const views = [...html.matchAll(/<\w+ id="([a-z]+)-view" class="view\b/g)].map((match) => match[1]);
  assert.ok(views.length >= 10);
  assert.deepEqual([...views].sort(), [...SCREEN_VIEWS].sort());
  // app.js names a provider for each, and the screen script loads before it.
  const app = readFileSync(path.join(renderer, "app.js"), "utf8");
  const block = app.match(/providers: \{([\s\S]*?)\n {4}\},/);
  assert.ok(block, "app.js no longer lists its providers in one object: update this test");
  const code = block[1].replace(/\/\/.*$/gm, "");
  const named = [...code.matchAll(/(?:^|,)\s*([a-z]+):/gm)].map((match) => match[1]);
  assert.deepEqual([...named].sort(), [...SCREEN_VIEWS].sort());
  assert.ok(html.indexOf("screen-context.js") < html.indexOf("boot.js"));
});

test("a missing or unknown provider is reported at start", () => {
  const problems = [];
  const { globe, ...rest } = every(() => null);
  createScreen({ activeView: () => "globe", providers: { ...rest, atlas: () => null }, onProblem: (error) => problems.push(error.message) });
  assert.deepEqual(problems, ["Screen providers: missing globe, unknown atlas."]);
  createScreen({ activeView: () => "globe", providers: every(() => null), onProblem: (error) => problems.push(error) });
  assert.equal(problems.length, 1);
});

test("the snapshot is of the view that is shown, and a fresh copy", () => {
  let active = "library";
  const state = { mode: "document", status: "ready", document: "3f0c1a2b_v1", part: { kind: "table", number: 2 } };
  const snapshot = createScreen({
    activeView: () => active, providers: { ...every(() => null), library: () => state, assets: () => ({ mode: "table", status: "ready", view: "library", v: 9 }) },
  });
  const taken = snapshot();
  assert.deepEqual(taken, { v: VERSION, view: "library", mode: "document", status: "ready", document: "3f0c1a2b_v1", part: { kind: "table", number: 2 } });
  assert.deepEqual(Object.keys(taken).slice(0, 2), ["v", "view"]);
  // What the panel changes later is not in the question that was sent.
  state.part.number = 5;
  assert.equal(taken.part.number, 2);
  // A provider cannot pretend to be another view or version.
  active = "assets";
  assert.deepEqual([snapshot().view, snapshot().v], ["assets", VERSION]);
  // A view that reports nothing, or a view that is not known, sends nothing.
  active = "globe";
  assert.equal(snapshot(), null);
  active = "atlas";
  assert.equal(snapshot(), null);
});

test("a provider that fails or reports too much sends nothing", () => {
  const problems = [];
  let provider = () => { throw new Error("broken"); };
  const snapshot = createScreen({
    activeView: () => "library", providers: { ...every(() => null), library: () => provider() }, onProblem: (error) => problems.push(error.message),
  });
  assert.equal(snapshot(), null);
  provider = () => ({ mode: "list", status: "ready", search: "x".repeat(5000) });
  assert.equal(snapshot(), null);
  provider = () => ({ status: "ready" });
  assert.equal(snapshot(), null);
  assert.equal(problems.length, 2);
  assert.match(problems[1], /reported \d+ characters/);
});

test("the Library reports the open document version, how it is read, and a part on its own", () => {
  assert.equal(libraryScreen({ document: null, reading: "pages", part: { picture: 3 } }), null);
  assert.deepEqual(libraryScreen({ document: "3f0c1a2b_v2", reading: "text", part: null }),
    { mode: "document", status: "ready", document: "3f0c1a2b_v2", reading: "text" });
  assert.deepEqual(libraryScreen({ document: "3f0c1a2b_v2", reading: "both", part: { picture: 3 } }).part,
    { kind: "picture", number: 3, display: "standalone" });
  assert.equal("reading" in libraryScreen({ document: "3f0c1a2b_v2", reading: "other", part: null }), false);
});

test("the Assets view reports the saved table that is open", () => {
  assert.equal(assetScreen({ shown: null }), null);
  assert.deepEqual(assetScreen({ shown: "0a1b2c3d_v4" }), { mode: "table", status: "ready", asset: "0a1b2c3d_v4" });
});

const { createCollectionState, collectionScreen } = require("../../src/frontend/renderer/panels/collection-panel.js");
const A = "594f977b-0f9f-4a60-954d-68551f7d2840";
const B = "11111111-1111-4111-8111-111111111111";

test("Collections: the list, one collection, and Back", () => {
  const state = createCollectionState();
  const list = state.begin("list", null);
  assert.deepEqual(state.screen, { mode: "list", status: "loading" });
  state.drawn(list);
  assert.deepEqual(state.screen, { mode: "list", status: "ready" });
  const topic = state.begin("list", "ocr");
  state.drawn(topic);
  assert.deepEqual(state.screen, { mode: "list", status: "ready", topic: "ocr" });
  // Opening a collection: while it loads, nothing is confirmed, and the list's topic is gone.
  const open = state.begin("detail");
  assert.deepEqual(state.screen, { mode: "detail", status: "loading" });
  state.drawn(open, A);
  assert.deepEqual(state.screen, { mode: "detail", status: "ready", collection_id: A });
  // Back: the list, without the collection.
  const back = state.begin("list", null);
  state.drawn(back);
  assert.deepEqual(state.screen, { mode: "list", status: "ready" });
  assert.equal(JSON.stringify(state.screen).includes(A), false);
});

test("Collections: only the latest request draws", () => {
  const state = createCollectionState();
  const first = state.begin("detail");
  const second = state.begin("detail");
  // B's answer comes first, then A's, which is too old to change anything.
  state.drawn(second, B);
  state.drawn(first, A);
  state.failed(first);
  assert.deepEqual(state.screen, { mode: "detail", status: "ready", collection_id: B });
  assert.equal(state.isLatest(first), false);
});

test("Collections: more members keep the collection, edit and cancel, and a failed load", () => {
  const state = createCollectionState();
  state.drawn(state.begin("detail"), A);
  state.editing(true);
  assert.deepEqual(state.screen, { mode: "edit", status: "ready", collection_id: A });
  // Show more: same collection, still being edited; a failure of it changes nothing.
  const more = state.more();
  assert.deepEqual(state.screen, { mode: "edit", status: "ready", collection_id: A });
  state.failed(more);
  state.drawn(more, A);
  assert.deepEqual(state.screen, { mode: "edit", status: "ready", collection_id: A });
  state.editing(false);
  assert.equal(state.screen.mode, "detail");
  // Another collection fails to open: nothing is confirmed, not even A.
  const other = state.begin("detail");
  state.failed(other);
  assert.deepEqual(state.screen, { mode: "detail", status: "error" });
  // Editing needs a collection that is shown.
  state.editing(true);
  assert.deepEqual(state.screen, { mode: "detail", status: "error" });
});

test("Collections: what the chat is told, from the state", () => {
  assert.equal(collectionScreen({ mode: "detail", status: "ready", shown: null, topic: null, editing: false }), null);
  assert.deepEqual(collectionScreen({ mode: "list", status: "error", shown: null, topic: "ocr", editing: false }),
    { mode: "list", status: "error" });
});
