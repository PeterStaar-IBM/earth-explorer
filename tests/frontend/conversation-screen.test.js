// A question takes what is on screen once, when it is asked (plan of the chat's screen context, §7 step 6).
const assert = require("node:assert/strict");
const { test } = require("node:test");

// A node that takes any DOM call, enough for the chat log of a conversation.
function fakeNode() {
  const node = {
    children: [], className: "", textContent: "", hidden: false, scrollTop: 0, scrollHeight: 0, clientHeight: 0,
    classList: { add() {}, remove() {}, toggle() {} }, style: {}, dataset: {},
    setAttribute() {}, addEventListener() {}, matches: () => false, querySelector: () => null,
    append(...items) { node.children.push(...items); },
    replaceChildren(...items) { node.children = items; },
    get lastElementChild() { return node.children.at(-1) ?? null; },
  };
  return node;
}

function setup() {
  globalThis.document = { createElement: fakeNode, hasFocus: () => true };
  // Other scripts of the page.
  Object.assign(globalThis, require("../../src/frontend/renderer/session-restore.js"));
  delete require.cache[require.resolve("../../src/frontend/renderer/conversation.js")];
  return require("../../src/frontend/renderer/conversation.js");
}

// A fake backend: each chat waits until the test lets it answer, and keeps the screen that it was sent.
function backend() {
  const sent = [];
  const waiting = [];
  const call = async (method, ...args) => {
    if (method !== "chat") {
      return {};
    }
    const [, , , screen, onEvent] = args;
    sent.push(screen);
    await new Promise((resolve) => waiting.push(resolve));
    onEvent({ text: "Done." });
    return { messages: [{ role: "assistant", content: "Done." }] };
  };
  return { call, sent, release: () => waiting.shift()?.() };
}

const options = (id, call, screen) => ({ id, call, screen, debug: () => {}, onChange: () => {}, onMap: () => {} });
const tick = () => new Promise((resolve) => setImmediate(resolve));

test("the screen is taken once, when the question is asked; navigating later is for the next question", async () => {
  const { createConversation } = setup();
  const { call, sent, release } = backend();
  let view = { v: 1, view: "collections", mode: "detail", status: "ready", collection_id: "594f977b-0f9f-4a60-954d-68551f7d2840" };
  let taken = 0;
  const conversation = createConversation(options("a", call, () => {
    taken += 1;
    return view;
  }));
  const answer = conversation.ask("extract the metadata of this collection", "Test", false);
  await tick();
  assert.equal(taken, 1);
  // The user goes Back while the model works: the question that was sent keeps its collection.
  view = { v: 1, view: "collections", mode: "list", status: "ready" };
  release();
  await answer;
  assert.equal(taken, 1);
  assert.equal(sent[0].collection_id, "594f977b-0f9f-4a60-954d-68551f7d2840");
  // The next question takes the list.
  const next = conversation.ask("and now?", "Test", false);
  await tick();
  release();
  await next;
  assert.deepEqual([taken, sent[1].mode, "collection_id" in sent[1]], [2, "list", false]);
  delete globalThis.document;
});

test("two sessions that answer at once each keep the screen of their own question", async () => {
  const { createConversation } = setup();
  const { call, sent, release } = backend();
  let view = { v: 1, view: "library", mode: "document", status: "ready", document: "11111111_v1" };
  const screen = () => view;
  const first = createConversation(options("a", call, screen));
  const second = createConversation(options("b", call, screen));
  const one = first.ask("who wrote this?", "Test", false);
  await tick();
  // The user switches session, which shows the globe, and asks there.
  view = { v: 1, view: "globe", mode: "map", status: "ready", place: "Lyon" };
  const two = second.ask("what is here?", "Test", false);
  await tick();
  release();
  release();
  await Promise.all([one, two]);
  assert.deepEqual(sent.map(({ view: name }) => name), ["library", "globe"]);
  assert.equal(sent[0].document, "11111111_v1");
  delete globalThis.document;
});

test("the Library shows changed titles once they are saved, not when the model asks for them", async () => {
  const { createConversation } = setup();
  const seen = [];
  const call = async (_method, ...args) => {
    const onEvent = args[4];
    onEvent({ tool: { id: "1", name: "edit_document_metadata", title: "Edit document metadata", details: "", arguments: "{}" } });
    onEvent({ tool_result: { id: "1", ok: true, summary: "Changes 1 document when the answer ends", content: "{}" } });
    seen.push("asked");
    onEvent({ library: { changed: 1 } });
    return { messages: [] };
  };
  const conversation = createConversation({ ...options("a", call, () => null), onLibraryChanged: () => seen.push("library"), onMap: () => seen.push("map") });
  await conversation.ask("set the title", "Test", false);
  assert.deepEqual(seen, ["asked", "library"]);
});

test("an answer that broke off stays on screen, and is not sent with the next question", async () => {
  const { createConversation } = setup();
  const sent = [];
  const replies = [{ status: "incomplete", reason: "length" }, { status: "complete" }, { status: "complete" }];
  const call = async (method, ...args) => {
    if (method !== "chat") {
      return {};
    }
    sent.push([...args[5].turns.map(({ question, answer }) => `${question}: ${answer}`), args[2][0].content]);
    args[4]({ text: "Text." });
    const turn = { agent: args[5].agent, destination: "here", answer: `Answer ${sent.length}` };
    return { messages: [{ role: "assistant", content: turn.answer }], turn, ...replies.shift() };
  };
  const conversation = createConversation(options("a", call, () => null));
  for (const question of ["one", "two", "three"]) {
    await conversation.ask(question, "Test", false);
  }
  assert.deepEqual(sent, [["one"], ["two"], ["two: Answer 2", "three"]]);
  delete globalThis.document;
});

test("another agent is saved at once and answers the next question; the answer that is being written keeps its own", async () => {
  const { createConversation } = setup();
  const { restoreAgent, restoreTurns } = require("../../src/frontend/renderer/session-restore.js");
  const log = [];
  const asked = [];
  let release = null;
  const call = async (method, ...args) => {
    if (method === "logEntry") {
      log.push(args[1]);
    }
    if (method !== "chat") {
      return {};
    }
    asked.push([args[2][0].content, args[5].agent, args[5].forward]);
    await new Promise((resolve) => { release = resolve; });
    return { messages: [{ role: "assistant", content: "Ok." }], status: "complete", turn: { agent: args[5].agent, destination: "gateway", answer: "Ok." } };
  };
  const conversation = createConversation({ ...options("a", call, () => null), started: true, agent: "documents" });
  const first = conversation.ask("one", "Test", false);
  conversation.setAgent("geo");
  release();
  await first;
  assert.deepEqual(conversation.destinations(), ["gateway"]);
  conversation.forward.set("gateway", true);
  const second = conversation.ask("two", "Test", false, { destination: "gateway" });
  release();
  await second;
  const third = conversation.ask("three", "Test", false, { agent: "documents", destination: "other" });
  release();
  await third;
  assert.deepEqual(asked, [["one", "documents", false], ["two", "geo", true], ["three", "documents", false]]);
  // Continue asked another agent, and the chosen one stays.
  assert.equal(conversation.agent, "geo");
  // The choice was written before the answer of the other agent ended, and no question followed it.
  assert.deepEqual(log, [{ type: "agent", agent: "geo" }]);
  const entries = [{ type: "user", text: "one" }, { type: "model_request", step: 1 }, ...log,
    { type: "finished", status: "complete", agent: "documents" }];
  assert.equal(restoreAgent(entries), "geo");
  assert.equal(restoreTurns(entries)[0].agent, "documents");
  assert.equal(restoreAgent([{ type: "user", text: "old" }]), "general");
  delete globalThis.document;
});

test("only map events change the map, show_view asks the window, and an unknown event changes nothing", async () => {
  const { createConversation } = setup();
  const maps = [];
  const asked = [];
  const saved = [];
  const events = [{ novelty: 1 }, { navigation: { id: "n1", view: "jobs", state: "running" } }, { clear: true }];
  const call = async (method, ...args) => {
    if (method === "chat") {
      events.forEach(args[4]);
      return { messages: [] };
    }
    if (method === "holdEntry") {
      saved.push(args[1]);
    }
    return {};
  };
  const conversation = createConversation({
    ...options("n", call, () => null), onMap: (_session, event, moves) => maps.push([event, moves]),
    onNavigate: async (_session, destination, { asked: moves, isCurrent }) => {
      asked.push([destination, moves, isCurrent()]);
      return { outcome: "deferred", reason: "moved" };
    },
  });
  await conversation.ask("show the running jobs", "Test", false, { moves: 4 });
  await tick();
  assert.deepEqual(maps, [[{ clear: true }, 4]]);
  assert.deepEqual(asked, [[{ view: "jobs", state: "running" }, 4, true]]);
  assert.deepEqual(saved, [{ type: "navigation_result", id: "n1", outcome: "deferred", reason: "moved" }]);
  delete globalThis.document;
});
