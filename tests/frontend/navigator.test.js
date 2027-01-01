const assert = require("node:assert/strict");
const { test } = require("node:test");
const { createNavigator, destinationName, reached } = require("../../src/frontend/renderer/navigator");

// A window with one session: what open() shows, and when it is done, is up to the test.
function setup() {
  const state = { session: "a", editing: false, opened: [], screen: null, finish: null, error: null };
  const view = createNavigator({
    active: () => state.session, isEditing: () => state.editing, screen: () => state.screen,
    async open(destination) {
      state.opened.push(destination);
      if (state.slow) {
        await new Promise((resolve) => { state.finish = resolve; });
      }
      if (state.error) {
        throw new Error(state.error);
      }
      state.screen = { ...destination, status: "ready" };
    },
  });
  return { state, view };
}
const jobs = { view: "jobs", state: "running" };

test("a view opens while the user stays, also a second one for the same question", async () => {
  const { state, view } = setup();
  const question = { session: "a", asked: view.moves };
  assert.deepEqual(await view.go({ ...question, destination: jobs }), { outcome: "opened" });
  assert.deepEqual(await view.go({ ...question, destination: { view: "collections" } }), { outcome: "opened" });
  assert.equal(state.opened.length, 2);
});

test("who went elsewhere, edits or is in another session keeps the screen, and can open it with a click", async () => {
  const { state, view } = setup();
  const question = { session: "a", asked: view.moves };
  state.editing = true;
  assert.deepEqual(await view.go({ ...question, destination: jobs }), { outcome: "deferred", reason: "editing" });
  // A button does not throw away what is typed either.
  assert.equal((await view.choose(jobs)).outcome, "deferred");
  state.editing = false;
  // Away and back, or another thing in the same view, is a move too.
  assert.deepEqual(await view.go({ ...question, destination: jobs }), { outcome: "deferred", reason: "moved" });
  state.session = "b";
  assert.deepEqual(await view.go({ ...question, asked: view.moves, destination: jobs }), { outcome: "deferred", reason: "session" });
  assert.deepEqual(state.opened, []);
  assert.deepEqual(await view.choose(jobs), { outcome: "opened" });
});

test("what changes while it loads is superseded, and an old question opens nothing", async () => {
  for (const change of [({ view }) => view.moved(), ({ state }) => { state.session = "b"; }, ({ now }) => { now.current = false; }]) {
    const { state, view } = setup();
    const now = { current: true };
    state.slow = true;
    const going = view.go({ session: "a", asked: view.moves, isCurrent: () => now.current, destination: jobs });
    change({ state, view, now });
    state.finish();
    assert.deepEqual(await going, { outcome: "superseded" });
  }
  const { state, view } = setup();
  assert.deepEqual(await view.go({ session: "a", asked: 0, isCurrent: () => false, destination: jobs }), { outcome: "superseded" });
  // A later request of the same question wins.
  state.slow = true;
  const first = view.go({ session: "a", asked: 0, destination: jobs });
  const finishFirst = state.finish;
  const second = view.go({ session: "a", asked: 0, destination: { view: "globe" } });
  state.finish();
  assert.equal((await second).outcome, "opened");
  finishFirst();
  assert.equal((await first).outcome, "superseded");
  assert.equal(state.opened.length, 2);
});

test("only what is really on screen counts as opened", async () => {
  const { state, view } = setup();
  state.error = "It is gone.";
  assert.deepEqual(await view.go({ session: "a", asked: 0, destination: jobs }), { outcome: "failed", reason: "It is gone." });
  const ready = (fields) => ({ status: "ready", ...fields });
  assert.ok(reached({ view: "jobs" }, ready({ view: "jobs", mode: "list" })));
  assert.ok(!reached({ view: "jobs" }, ready({ view: "jobs", mode: "list", state: "failed" })), "a filter was left");
  assert.ok(!reached({ view: "jobs" }, ready({ view: "jobs", mode: "detail", job: 3 })));
  assert.ok(!reached({ view: "library", document: "aaaaaaaa_v1" }, ready({ view: "library", document: "aaaaaaaa_v2" })));
  const part = { kind: "picture", number: 3, display: "standalone" };
  assert.ok(reached({ view: "library", document: "aaaaaaaa_v1", picture: 3 }, ready({ view: "library", document: "aaaaaaaa_v1", reading: "both", part })));
  assert.ok(!reached({ view: "library", document: "aaaaaaaa_v1", picture: 3 }, ready({ view: "library", document: "aaaaaaaa_v1" })));
  assert.ok(!reached({ view: "jobs" }, { view: "jobs", status: "loading" }));
  assert.ok(!reached({ view: "jobs" }, null));
});

test("a destination has a name for its button", () => {
  assert.deepEqual([{ view: "jobs", job: 4 }, { view: "jobs", state: "waiting_for_start" }, { view: "library", document: "x", picture: 2 },
    { view: "assets", asset: "x" }, { view: "globe" }].map(destinationName),
  ["job #4", "the jobs: waiting for start", "picture 2", "the table", "the globe"]);
});
