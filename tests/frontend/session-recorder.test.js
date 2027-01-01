const assert = require("node:assert/strict");
const { test } = require("node:test");
const { createSessionRecorder } = require("../../src/frontend/main/session-recorder");

test("the log keeps that the model saw a picture, not the picture", () => {
  const written = [];
  const recorder = createSessionRecorder({ write: async (entry) => written.push(entry) });
  const answer = recorder.startAnswer("Test");
  const output = { document_id: "3f0c1a2b_v1", picture: 1, caption: "Figure 1: A map." };
  answer.add({ tool: { id: "a", name: "read_document", title: "Read document", details: "picture 1", arguments: "{}" } });
  answer.add({ tool_result: { id: "a", ok: true, summary: "Picture 1", content: JSON.stringify(output), shown: true } });
  answer.add({ tool: { id: "b", name: "read_document", title: "Read document", details: "part 1", arguments: "{}" } });
  answer.add({ tool_result: { id: "b", ok: true, summary: "Part 1 of 1", content: "{}" } });
  const results = written.filter(({ type }) => type === "tool_result");
  assert.deepEqual([results[0].shown, results[0].output], [true, output]);
  assert.equal("shown" in results[1], false);
});

test("an answer that broke off ends once in the log, and is not restored as one that the model remembers", () => {
  const { restoreTurns } = require("../../src/frontend/renderer/session-restore");
  const written = [{ type: "user", text: "wells" }, { type: "model_request", step: 1 }];
  const answer = createSessionRecorder({ write: async (entry) => written.push(entry) }).startAnswer("Test");
  answer.add({ text: "There are" });
  answer.finish("incomplete", "length");
  answer.finish("stopped");
  const ends = written.filter(({ type }) => type === "finished");
  assert.deepEqual(ends.map(({ status, error }) => [status, error]), [["incomplete", "length"]]);
  assert.ok(written.some(({ type, text }) => type === "answer" && text === "There are"));
  assert.deepEqual(restoreTurns(written), []);
});

test("the end of an answer says who gave it, where, and what it used, so that the session goes on the same way", () => {
  const { restoreTurns } = require("../../src/frontend/renderer/session-restore");
  const written = [{ type: "user", text: "wells" }, { type: "model_request", step: 1 }];
  const { startAnswer } = createSessionRecorder({ write: async (entry) => written.push(entry) });
  const answer = startAnswer("Gateway", "documents");
  answer.add({ text: "42." });
  const references = [{ kind: "table", asset: "12345678_v2", purpose: "saved" }];
  answer.finish("complete", undefined, { agent: "documents", model: "Own model", destination: "gateway.test:443", references, answer: "42." });
  assert.deepEqual(restoreTurns(written), [{
    agent: "documents", model: "Own model", destination: "gateway.test:443", status: "complete", question: "wells", answer: "42.",
    references, messages: [{ role: "assistant", content: "42." }],
  }]);
  // One that is stopped also says whose it was.
  startAnswer("Gateway", "geo").finish("stopped");
  assert.equal(written.at(-1).agent, "geo");
});
