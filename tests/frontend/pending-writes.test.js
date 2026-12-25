const assert = require("node:assert/strict");
const { test } = require("node:test");
const { createPendingWrites } = require("../../src/frontend/main/pending-writes");

const later = (ms, value) => new Promise((resolve) => setTimeout(() => resolve(value), ms));

test("the quit waits for the writes of a window that is closed already", async () => {
  const writes = createPendingWrites();
  let written = false;
  // The window closes: its last write is slow.
  writes.track(later(50).then(() => { written = true; }));
  // The quit comes at once, when the window has no sessions any more.
  assert.equal(await writes.settled(1_000), true);
  assert.equal(written, true);
  assert.equal(writes.size, 0);
});

test("the wait has a limit, and a failed write doesn't stop it", async () => {
  const writes = createPendingWrites();
  writes.track(Promise.reject(new Error("the backend is gone")));
  writes.track(later(5_000));
  const started = Date.now();
  assert.equal(await writes.settled(100), false);
  assert.ok(Date.now() - started < 1_000);
});

test("without writes, the quit doesn't wait", async () => {
  assert.equal(await createPendingWrites().settled(10_000), true);
});
