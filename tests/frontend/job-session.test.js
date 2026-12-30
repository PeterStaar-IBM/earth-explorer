// The session of one document in an analysis job: each entry as a line, with its texts under it.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { createJobSession, createSessionList, sessionLine } = require("../../src/frontend/renderer/panels/job-session.js");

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

test("entries of steps that run at the same time go under their own step", async () => {
  const node = (tag) => {
    const made = { tag, childNodes: [], append: (...nodes) => made.childNodes.push(...nodes), addEventListener() {} };
    return made;
  };
  globalThis.document = { createElement: node };
  const step = (position) => ({ type: "step", position, label: `picture ${position}` });
  const done = (position) => ({ type: "step_result", position, state: "failed", reason: `no ${position}` });
  const entries = [{ type: "attempt", attempt: 1 }, step(1), step(2), done(2), done(1), { type: "attempt", attempt: 2 }, step(1), done(1), { type: "finished", state: "done" }];
  const view = createJobSession({ call: async () => ({ file: "f", entries }), id: "b" });
  await view.load();
  const lines = view.element.childNodes[1].childNodes.map((each) => (each.tag === "div" ? each.childNodes.map(({ childNodes }) => childNodes.at(-1)) : each.childNodes.at(-1)));
  assert.deepEqual(lines, ["Attempt 1", ["Step 1: picture 1", "Step 1 failed: no 1"], ["Step 2: picture 2", "Step 2 failed: no 2"],
    "Attempt 2", ["Step 1: picture 1", "Step 1 failed: no 1"], "Done"]);
  delete globalThis.document;
});

test("the sessions of a job are asked for when they are open, and followed while a document is read", async () => {
  const node = () => {
    const made = {
      childNodes: [], listeners: {}, scrollHeight: 100, scrollTop: 60, clientHeight: 40,
      append: (...nodes) => made.childNodes.push(...nodes), replaceChildren: (...nodes) => { made.childNodes = nodes; },
      addEventListener: (name, run) => { made.listeners[name] = run; },
    };
    return made;
  };
  const tick = () => new Promise((resolve) => setTimeout(resolve, 5));
  globalThis.document = { createElement: node };
  const asked = [];
  const items = [{ ordinal: 1, label: "Alpha", state: "running", session: "s1" }, { ordinal: 2, label: "Beta", state: "waiting" }];
  const call = async (method, id, state, cursor) => {
    asked.push(method === "jobItems" ? `items ${cursor}` : id);
    return method === "jobItems" ? { items: items.map((item) => ({ ...item })), has_more: false, next_cursor: null }
      : { file: "f", entries: [{ type: "attempt", attempt: 1 }] };
  };
  const list = createSessionList({ call, number: 5 });
  const job = (state, running) => ({ state, counts: { running }, progress: { documents: { total: 2 } } });
  list.show(job("running", 1));
  await tick();
  assert.deepEqual(asked, []);
  assert.equal(list.element.childNodes[0].childNodes[1].textContent, "2 documents · 1 in progress");
  list.element.open = true;
  list.element.listeners.toggle();
  await tick();
  const [alpha, beta] = list.element.childNodes[1].childNodes;
  assert.deepEqual(asked, ["items null"]);
  assert.match(beta.childNodes[1].childNodes[0].childNodes[0], /not started/);
  // Only the one that is open is read, and it scrolls with what is new.
  alpha.open = true;
  alpha.listeners.toggle();
  await tick();
  assert.deepEqual(asked, ["items null", "s1"]);
  assert.equal(alpha.childNodes[1].scrollTop, 100);
  list.show(job("running", 1));
  await tick();
  assert.deepEqual(asked.slice(2), ["items null", "s1"]);
  // Once more when it has ended, and then no more.
  items[0].state = "done";
  items[1] = { ordinal: 2, label: "Beta", state: "failed", reason: "No answer.", session: "s2" };
  list.show(job("done_with_errors", 0));
  await tick();
  list.show(job("done_with_errors", 0));
  await tick();
  assert.deepEqual(asked.slice(4), ["items null", "s1", "items null"]);
  assert.equal(list.element.childNodes[1].childNodes[0], alpha);
  assert.equal(beta.childNodes[0].childNodes.at(-1).textContent, "failed: No answer.");
  delete globalThis.document;
});
