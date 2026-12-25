const assert = require("node:assert/strict");
const { gzipSync } = require("node:zlib");
const { test } = require("node:test");
const { createSessionLog } = require("../../src/frontend/main/session-log");

// A backend that answers slowly, the first answer slowest, and records what it gets.
function fakeBackend({ failOnce = false } = {}) {
  const received = [];
  let calls = 0;
  const later = (value, delay) => new Promise((resolve) => setTimeout(() => resolve(value), delay));
  return {
    received,
    async appendSession(body) {
      calls += 1;
      if (failOnce && calls === 1) {
        throw new TypeError("fetch failed");
      }
      received.push(["append", body]);
      return later({ file: "2026-12-17_06-11-31.jsonl" }, Math.max(0, 30 - received.length * 10));
    },
    async holdSession(id, file, entry) {
      received.push(["hold", { id, file, entry }]);
    },
    async closeSession(id) {
      received.push(["close", { id }]);
    },
  };
}

test("the entries of a session go to the backend in order, with their own time", async () => {
  const backend = fakeBackend();
  let tick = 0;
  const log = createSessionLog(backend, { id: "s1", now: () => new Date(Date.UTC(2026, 11, 17, 5, 11, tick++)) });
  await assert.rejects(log.write("text"), /not valid/);
  log.hold({ type: "system" });
  const first = log.write({ type: "user", text: "show me Paris" });
  log.write({ type: "markers" }, { sets: [1, 2] });
  log.write({ type: "api_response" }, gzipSync("{}"));
  assert.equal(log.file, null);
  assert.equal(await first, "2026-12-17_06-11-31.jsonl");
  await log.close();
  assert.equal(log.file, "2026-12-17_06-11-31.jsonl");

  assert.deepEqual(backend.received.map(([call, { entry }]) => [call, entry?.type]), [
    ["hold", "system"], ["append", "user"], ["append", "markers"], ["append", "api_response"], ["close", undefined],
  ]);
  const [, user] = backend.received[1];
  assert.deepEqual([user.id, user.file, user.entry.time], ["s1", null, "2026-12-17T05:11:01.000Z"]);
  assert.match(user.request_id, /^[0-9a-f-]{36}$/);
  assert.deepEqual(backend.received[2][1].data, { sets: [1, 2] });
  assert.equal(Buffer.from(backend.received[3][1].data_gzip, "base64").toString("hex"), gzipSync("{}").toString("hex"));
});

test("a write that could not reach the backend is sent again once, with the same request ID", async () => {
  const backend = fakeBackend({ failOnce: true });
  const log = createSessionLog(backend, { id: "s2", file: "old.jsonl" });
  assert.equal(await log.write({ type: "user", text: "hi" }), "2026-12-17_06-11-31.jsonl");
  assert.equal(backend.received.length, 1);
  assert.equal(backend.received[0][1].file, "old.jsonl");
});

test("a failed write doesn't stop the next one", async () => {
  const backend = fakeBackend();
  backend.appendSession = async (body) => {
    if (body.entry.type === "bad") {
      throw new Error("This log entry is too long.");
    }
    backend.received.push(body.entry.type);
    return { file: "x.jsonl" };
  };
  const log = createSessionLog(backend, { id: "s3" });
  await assert.rejects(log.write({ type: "bad" }), /too long/);
  await log.write({ type: "user" });
  assert.deepEqual(backend.received, ["user"]);
});
