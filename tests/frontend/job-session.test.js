// The session of one document in an analysis job: each entry as a line, with its texts under it.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { createJobSession, sessionLine } = require("../../src/frontend/renderer/panels/job-session.js");

test("requests, answers and what became of them", () => {
  const request = sessionLine({ type: "request", call: 7, repair: true, body: { model: "small", max_tokens: 9, messages: [{ role: "user", content: "How long?" }] } });
  assert.match(request.title, /^Request 7 to small, again/);
  assert.deepEqual(request.texts, [["user", "How long?"], ["settings", '{\n  "model": "small",\n  "max_tokens": 9\n}']]);
  const answer = sessionLine({ type: "answer", call: 7, text: "4", thinking: "Hm.", seconds: 1.5, input_tokens: 5539, output_tokens: null });
  assert.equal(answer.title, "Answer 7: 1.5 s, 5,539 tokens in, ? out");
  assert.deepEqual(answer.texts, [["thinking", "Hm."], ["answer", "4"]]);
  assert.equal(sessionLine({ type: "check", call: 7, usable: false, reason: "No JSON." }).title, "Answer 7 was not used: No JSON.");
  assert.equal(sessionLine({ type: "no_answer", call: 8, outcome: "failed", code: "server_error", status: 500 }).title, "No answer to request 8: server error (500)");
  assert.equal(sessionLine({ type: "finished", state: "failed", reason: "It broke." }).title, "Failed: It broke.");
  assert.equal(sessionLine({ type: "session" }), null);
});

test("a session that grows adds only what is new, and texts are drawn when they are opened", async () => {
  const node = () => {
    const made = { childNodes: [], listeners: {}, append: (...nodes) => made.childNodes.push(...nodes), addEventListener: (name, run) => { made.listeners[name] = run; } };
    return made;
  };
  globalThis.document = { createElement: node };
  const entries = [{ type: "session" }, { type: "attempt", attempt: 1 }, { type: "answer", call: 1, text: "4", seconds: 1 }];
  const view = createJobSession({ call: async (method, id) => ({ id, method, file: "sessions/jobs/a/b.jsonl", entries: [...entries] }), id: "b" });
  await view.load();
  const list = view.element.childNodes[1];
  assert.equal(list.childNodes.length, 2);
  const answer = list.childNodes[1];
  assert.equal(answer.childNodes.length, 1);
  answer.open = true;
  answer.listeners.toggle();
  answer.listeners.toggle();
  assert.equal(answer.childNodes.length, 3);
  entries.push({ type: "finished", state: "done" });
  await view.load();
  assert.equal(list.childNodes.length, 3);
  assert.equal(list.childNodes[1], answer);
  delete globalThis.document;
});
