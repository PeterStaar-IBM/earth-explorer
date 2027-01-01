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
    sent.push(args[2].map(({ content }) => content));
    args[4]({ text: "Text." });
    return { messages: [{ role: "assistant", content: `Answer ${sent.length}` }], ...replies.shift() };
  };
  const conversation = createConversation(options("a", call, () => null));
  for (const question of ["one", "two", "three"]) {
    await conversation.ask(question, "Test", false);
  }
  assert.deepEqual(sent, [["one"], ["two"], ["two", "Answer 2", "three"]]);
  delete globalThis.document;
});
