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
