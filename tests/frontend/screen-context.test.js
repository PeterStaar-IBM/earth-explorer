// What is open left of the chat (screen-context.js; plan of the chat's screen context, §7 step 2).
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { SCREEN_VIEWS, VERSION, createScreen } = require("../../src/frontend/renderer/screen-context.js");
const { libraryScreen } = require("../../src/frontend/renderer/panels/library-panel.js");
const { assetScreen } = require("../../src/frontend/renderer/panels/asset-panel.js");

const renderer = path.join(__dirname, "..", "..", "src", "frontend", "renderer");
const A = "594f977b-0f9f-4a60-954d-68551f7d2840";
const B = "11111111-1111-4111-8111-111111111111";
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
  const named = [...code.matchAll(/^\s*([a-z]+):/gm)].map((match) => match[1]);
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

const { createViewState } = require("../../src/frontend/renderer/screen-context.js");
const { createPartState } = require("../../src/frontend/renderer/panels/library-panel.js");

test("the Library reports the open document version, how it is read, and a part on its own", () => {
  const document = (fields) => libraryScreen({ mode: "document", status: "ready", document: "3f0c1a2b_v2", ...fields });
  assert.equal(libraryScreen({ mode: "document", status: "ready", document: null, part: { picture: 3 } }), null);
  assert.deepEqual(document({ reading: "text", part: null }),
    { mode: "document", status: "ready", document: "3f0c1a2b_v2", reading: "text" });
  assert.deepEqual(document({ reading: "both", part: { picture: 3 } }).part, { kind: "picture", number: 3, display: "standalone" });
  assert.equal("reading" in document({ reading: "other" }), false);
  assert.deepEqual(libraryScreen({ mode: "document", status: "loading", document: "3f0c1a2b_v2", part: { picture: 3 } }),
    { mode: "document", status: "loading" });
});

test("the Library list reports the filters that were applied, and nothing else", () => {
  assert.deepEqual(libraryScreen({ mode: "list", status: "ready", filters: { collection_id: A, search: "layout", model: undefined, pipeline: "" } }),
    { mode: "list", status: "ready", collection_id: A, search: "layout" });
  assert.deepEqual(libraryScreen({ mode: "list", status: "ready", filters: {} }), { mode: "list", status: "ready" });
  assert.deepEqual(libraryScreen({ mode: "list", status: "error", filters: { collection_id: A } }), { mode: "list", status: "error" });
});

test("the Assets view reports its list and the saved table that is open", () => {
  assert.deepEqual(assetScreen({ mode: "table", status: "ready", asset: "0a1b2c3d_v4" }), { mode: "table", status: "ready", asset: "0a1b2c3d_v4" });
  assert.equal(assetScreen({ mode: "table", status: "ready" }), null);
  assert.deepEqual(assetScreen({ mode: "list", status: "ready", filters: { collection_id: A } }), { mode: "list", status: "ready", collection_id: A });
  assert.deepEqual(assetScreen({ mode: "list", status: "ready", filters: {} }), { mode: "list", status: "ready" });
  assert.deepEqual(assetScreen({ mode: "table", status: "loading", asset: "0a1b2c3d_v4" }), { mode: "table", status: "loading" });
});

test("a view's state: only the latest request draws, more rows keep it, and ← shows the list at once", () => {
  const state = createViewState({ mode: "list" });
  const list = state.begin({ mode: "list" });
  state.drawn(list, { mode: "list", filters: { collection_id: A } });
  assert.deepEqual(state.now, { mode: "list", filters: { collection_id: A }, status: "ready" });
  // Two documents opened quickly; the first answers last and changes nothing.
  const first = state.begin({ mode: "document" });
  assert.deepEqual(state.now, { mode: "document", status: "loading" });
  const second = state.begin({ mode: "document" });
  state.drawn(second, { document: "22222222_v3" });
  state.drawn(first, { document: "11111111_v1" });
  state.failed(first);
  assert.deepEqual(state.now, { mode: "document", document: "22222222_v3", status: "ready" });
  // A failed open: nothing is confirmed.
  state.failed(state.begin({ mode: "document" }));
  assert.deepEqual(state.now, { mode: "document", status: "error" });
  // ← shows the list that was drawn, without a request; an open that was still on its way changes nothing.
  const late = state.begin({ mode: "document" });
  state.show({ mode: "list", filters: {} });
  state.drawn(late, { document: "33333333_v1" });
  assert.deepEqual(state.now, { mode: "list", filters: {}, status: "ready" });
  // More rows of the list keep it; their failure changes nothing.
  const more = state.more();
  state.failed(more);
  assert.equal(state.now.status, "ready");
});

test("a part on its own counts only once drawn, for the document that is still open", () => {
  const parts = createPartState();
  // A broken picture: never drawn, so never on screen.
  parts.begin("3f0c1a2b_v2");
  assert.equal(parts.part, null);
  // Drawn: on screen.
  const table = parts.begin("3f0c1a2b_v2");
  parts.drawn(table, { table: 2 }, "3f0c1a2b_v2");
  assert.deepEqual(parts.part, { table: 2 });
  // Closed before the picture decoded: it never appears.
  const picture = parts.begin("3f0c1a2b_v2");
  assert.equal(parts.part, null);
  parts.close();
  parts.drawn(picture, { picture: 3 }, "3f0c1a2b_v2");
  assert.equal(parts.part, null);
  // Another document opened meanwhile: the part of the old one is not shown.
  const old = parts.begin("3f0c1a2b_v2");
  parts.drawn(old, { picture: 3 }, "99999999_v1");
  assert.equal(parts.part, null);
  // Two parts asked for: only the latest counts.
  const one = parts.begin("3f0c1a2b_v2");
  const two = parts.begin("3f0c1a2b_v2");
  parts.drawn(two, { picture: 4 }, "3f0c1a2b_v2");
  parts.drawn(one, { picture: 1 }, "3f0c1a2b_v2");
  assert.deepEqual(parts.part, { picture: 4 });
  assert.equal(parts.isLatest(one), false);
});

const { createCollectionState, collectionScreen } = require("../../src/frontend/renderer/panels/collection-panel.js");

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

const { jobScreen } = require("../../src/frontend/renderer/panels/job-panel.js");
const { sessionScreen } = require("../../src/frontend/renderer/panels/session-panel.js");
const { settingsScreen } = require("../../src/frontend/renderer/panels/service-panel.js");
const { modelScreen } = require("../../src/frontend/renderer/panels/model-panel.js");
const { globeScreen } = require("../../src/frontend/renderer/screen-context.js");
const SENTINEL = "SENTINEL-sk-do-not-send";

test("Jobs: the list with its kind, or one job with the revision on screen", () => {
  assert.deepEqual(jobScreen({ mode: "list", status: "ready", kind: "library_add" }), { mode: "list", status: "ready", kind: "library_add" });
  assert.deepEqual(jobScreen({ mode: "list", status: "ready", kind: null, state: null }), { mode: "list", status: "ready" });
  assert.deepEqual(jobScreen({ mode: "list", status: "ready", kind: null, state: "running" }), { mode: "list", status: "ready", state: "running" });
  assert.deepEqual(jobScreen({ mode: "detail", status: "ready", job: 7, revision: 4, items: "failed" }),
    { mode: "detail", status: "ready", job: 7, revision: 4, items: "failed" });
  assert.equal(jobScreen({ mode: "detail", status: "ready", job: "7" }), null);
  assert.deepEqual(jobScreen({ mode: "detail", status: "loading", job: 7 }), { mode: "detail", status: "loading" });
  // A refresh of a running job keeps it, and takes the new revision.
  const state = createViewState({ mode: "list" });
  state.drawn(state.begin({ mode: "detail" }), { job: 7, revision: 4, items: "all" });
  const poll = state.more();
  assert.equal(jobScreen(state.now).job, 7);
  state.drawn(poll, { job: 7, revision: 5, items: "all" });
  assert.equal(jobScreen(state.now).revision, 5);
});

test("Sessions: another session, or the log of the one that asks; never its messages", () => {
  const id = "71b936b4-5794-4f02-ab38-3ffb7fd51da9";
  assert.deepEqual(sessionScreen({ mode: "detail", status: "ready", session: id }, "other"), { mode: "detail", status: "ready", session: id });
  assert.deepEqual(sessionScreen({ mode: "detail", status: "ready", session: id }, id), { mode: "detail", status: "ready", session: id, current: true });
  assert.deepEqual(sessionScreen({ mode: "detail", status: "ready", session: "2026-12-17_06-11-31.jsonl" }, id).session, "2026-12-17_06-11-31.jsonl");
  assert.equal(sessionScreen({ mode: "detail", status: "ready", session: "/Users/me/x.jsonl" }, id), null);
  assert.deepEqual(sessionScreen({ mode: "list", status: "ready" }), { mode: "list", status: "ready" });
});

test("Settings: an entry by its name only, never an address, key or draft", () => {
  assert.deepEqual(settingsScreen("nominatim"), { mode: "detail", status: "ready", name: "nominatim" });
  assert.deepEqual(settingsScreen(null), { mode: "list", status: "ready" });
  const server = { name: "Local", url: `http://127.0.0.1:11434/${SENTINEL}`, key: SENTINEL, api_key: SENTINEL };
  assert.deepEqual(modelScreen(server), { mode: "detail", status: "ready", name: "Local" });
  assert.deepEqual(modelScreen(null), { mode: "list", status: "ready" });
  // Through the snapshot that is sent: the key and the address never appear.
  const snapshot = createScreen({ activeView: () => "models", providers: { ...every(() => null), models: () => modelScreen(server) } });
  assert.equal(JSON.stringify(snapshot()).includes(SENTINEL), false);
});

test("Globe: the place and the tables whose results are shown", () => {
  assert.deepEqual(globeScreen(null), { mode: "map", status: "ready" });
  const map = { place: { display_name: "Delta State, Nigeria", lat: 5.5 }, sets: [{ items: [{ name: SENTINEL }] }],
    assets: ["0a1b2c3d_v1", "nope", "0a1b2c3d_v1", "1b2c3d4e_v2"] };
  assert.deepEqual(globeScreen(map), { mode: "map", status: "ready", place: "Delta State, Nigeria", assets: ["0a1b2c3d_v1", "1b2c3d4e_v2"] });
  assert.equal(JSON.stringify(globeScreen(map)).includes(SENTINEL), false);
  const many = Array.from({ length: 30 }, (_, index) => `${String(index).padStart(8, "0")}_v1`);
  assert.deepEqual(globeScreen({ assets: many }).assets, many.slice(-20));
  assert.equal(globeScreen({ place: { name: "Tarim Basin" } }).place, "Tarim Basin");
});

test("switching sessions shows the globe, and it reports the map of the session that is now active", () => {
  const sessions = {
    a: { id: "a", map: { place: { display_name: "Lyon" }, assets: ["0a1b2c3d_v1"] } },
    b: { id: "b", map: { place: null, assets: [] } },
  };
  let active = sessions.a;
  let view = "library";
  const snapshot = createScreen({
    activeView: () => view, providers: { ...every(() => null), globe: () => globeScreen(active?.map) },
  });
  view = "globe";
  assert.deepEqual(snapshot(), { v: VERSION, view: "globe", mode: "map", status: "ready", place: "Lyon", assets: ["0a1b2c3d_v1"] });
  active = sessions.b;
  assert.deepEqual(snapshot(), { v: VERSION, view: "globe", mode: "map", status: "ready" });
});

test("the Library reports how a document is read: text for one without page images (§11 R5)", () => {
  const document = (fields) => libraryScreen({ mode: "document", status: "ready", document: "3f0c1a2b_v2", ...fields });
  assert.equal(document({ reading: "both", pages: 12 }).reading, "both");
  assert.equal(document({ reading: "pages", pages: 0 }).reading, "text");
  assert.equal(document({ reading: "pages", pages: null }).reading, "text");
  // While the page count is not known, the choice is reported as it is.
  assert.equal(document({ reading: "pages" }).reading, "pages");
});

test("the globe reports the selected result by its name and place (§11 R6)", () => {
  const chosen = globeScreen({ assets: [] }, { name: "Rig 3", lat: 5.51234, lon: 6.0 });
  assert.deepEqual(chosen.marker, { name: "Rig 3", lat: 5.51234, lon: 6.0 });
  for (const wrong of [null, { name: "", lat: 1, lon: 1 }, { name: "x", lat: Number.NaN, lon: 1 }, { name: "x", lat: 91, lon: 1 },
    { name: "x", lat: 1 }]) {
    assert.equal("marker" in globeScreen({}, wrong), false, JSON.stringify(wrong));
  }
  assert.equal(globeScreen({}, { name: "y".repeat(500), lat: 0, lon: 0 }).marker.name.length, 200);
});

test("Show more or a poll of the old view never cancels an opening (§11 R7)", () => {
  for (const [name, state, open, draw] of [
    ["a view", createViewState({ mode: "list" }), (s) => s.begin({ mode: "document" }), (s, t) => s.drawn(t, { document: "3f0c1a2b_v2" })],
    ["Collections", createCollectionState(), (s) => s.begin("detail"), (s, t) => s.drawn(t, A)],
  ]) {
    state.drawn(name === "a view" ? state.begin({ mode: "list" }) : state.begin("list"));
    const opening = open(state);
    // The old list's Show more, while the opening waits: refused, so the opening still draws.
    const late = state.more();
    assert.equal(late, null, name);
    assert.equal(state.isLatest(late), false, name);
    state.drawn(late, {});
    state.failed(late);
    assert.equal(state.isLatest(opening), true, name);
    draw(state, opening);
    assert.equal((name === "a view" ? state.now : state.screen).status, "ready", name);
    // Once it is drawn, more of it is allowed again.
    assert.notEqual(state.more(), null, name);
  }
});

test("every caller of more() does nothing with null", () => {
  const fs = require("node:fs");
  const path = require("node:path");
  const folder = path.join(__dirname, "../../src/frontend/renderer/panels");
  const callers = [];
  for (const file of fs.readdirSync(folder).filter((name) => name.endsWith(".js"))) {
    const source = fs.readFileSync(path.join(folder, file), "utf8");
    for (const match of source.matchAll(/const current = [^;\n]*state\.more\(\)[^;\n]*;\n((?:\s*\/\/[^\n]*\n)*)\s*([^\n]*)/g)) {
      callers.push(file);
      assert.equal(match[2], "if (current === null) {", `${file}: ${match[0].split("\n")[0]}`);
    }
  }
  assert.deepEqual([...new Set(callers)].sort(),
    ["asset-panel.js", "collection-panel.js", "job-panel.js", "library-panel.js", "session-panel.js"]);
  assert.equal(callers.length, 8);
});
