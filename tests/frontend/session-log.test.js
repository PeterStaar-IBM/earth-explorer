const assert = require("node:assert/strict");
const { appendFileSync, mkdtempSync, readdirSync, rmSync, statSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { createSessionLog, listSessions, readSession, readSessionData } = require("../../src/frontend/main/session-log");

test("each session is saved in its own private file", async (t) => {
  const root = mkdtempSync(path.join(tmpdir(), "earth-explorer-"));
  t.after(() => rmSync(root, { recursive: true }));
  const directory = path.join(root, "sessions");
  const now = () => new Date(2026, 11, 17, 6, 11, 31);

  const first = createSessionLog(directory, { now });
  const second = createSessionLog(directory, { now });
  assert.throws(() => first.write("text"), /not valid/);
  assert.throws(() => readdirSync(directory), "an unused session has no file");

  const file = first.write({ type: "user", text: "show me\nParis" });
  first.write({ type: "place", name: "Paris" });
  second.write({ type: "user", text: "Rome" });
  assert.deepEqual(readdirSync(directory).sort(), ["2026-12-17_06-11-31.jsonl", "2026-12-17_06-11-31_2.jsonl"]);
  const entries = await readSession(directory, path.basename(file));
  assert.deepEqual(entries.map(({ type }) => type), ["session", "user", "place"]);
  assert.match(entries[0].id, /^[0-9a-f-]{36}$/);
  assert.equal(entries[1].text, "show me\nParis");
  assert.equal(entries[0].time, now().toISOString());
  assert.equal(statSync(file).mode & 0o077, 0);
});

test("saved sessions are listed with the latest first", async (t) => {
  const directory = mkdtempSync(path.join(tmpdir(), "earth-explorer-"));
  t.after(() => rmSync(directory, { recursive: true }));
  assert.deepEqual(await listSessions(path.join(directory, "missing")), []);

  const log = createSessionLog(directory, { now: () => new Date(2026, 11, 18) });
  log.write({ type: "user", text: "/model" });
  log.write({ type: "user", text: "show me\nParis" });
  // From before sessions had an ID, and cut off by a crash.
  const old = path.join(directory, "2026-12-17_06-00-00.jsonl");
  writeFileSync(old, '{"time":"2026-12-17T05:00:00.000Z","type":"user","text":"/go Rome"}\n');
  appendFileSync(old, '{"time":"2026');
  writeFileSync(path.join(directory, "notes.txt"), "Not a session");
  writeFileSync(path.join(directory, "empty.jsonl"), "");

  const sessions = await listSessions(directory);
  assert.deepEqual(sessions.map(({ summary }) => summary), ["show me Paris", "/go Rome"]);
  assert.equal(sessions[0].id, (await readSession(directory, sessions[0].file))[0].id);
  assert.equal(sessions[1].id, null);
  assert.equal((await readSession(directory, sessions[1].file))[1].type, "unreadable");
  // Large data is in a separate file, which the entry refers to.
  log.write({ type: "markers" }, { sets: [1, 2] });
  const { data } = (await readSession(directory, path.basename(log.file))).at(-1);
  assert.deepEqual(await readSessionData(directory, path.basename(log.file), data), { sets: [1, 2] });
  await assert.rejects(readSessionData(directory, path.basename(log.file), "../1.json.gz"), /not valid/);
  await assert.rejects(readSessionData(directory, path.basename(log.file), "9.json.gz"), /could not be read/);

  // A saved session can continue, without overwriting its data.
  const again = createSessionLog(directory, { file: path.basename(log.file) });
  again.write({ type: "markers" }, { sets: [3] });
  const continued = await readSession(directory, path.basename(log.file));
  assert.deepEqual([continued.filter(({ type }) => type === "session").length, continued.at(-1).data], [1, "2.json.gz"]);
  assert.deepEqual(await readSessionData(directory, path.basename(log.file), data), { sets: [1, 2] });

  // What happens by itself at the start is saved with the first real entry.
  const before = (await listSessions(directory)).length;
  const quiet = createSessionLog(directory, { now: () => new Date(2026, 11, 19) });
  quiet.hold({ type: "system" });
  assert.equal((await listSessions(directory)).length, before);
  quiet.write({ type: "user", text: "hi" });
  quiet.hold({ type: "warm_up" });
  assert.deepEqual((await readSession(directory, path.basename(quiet.file))).map(({ type }) => type), ["session", "system", "user", "warm_up"]);

  await assert.rejects(readSession(directory, "../models.yaml"), /not valid/);
  await assert.rejects(readSession(directory, "gone.jsonl"), /no longer exists/);
});
