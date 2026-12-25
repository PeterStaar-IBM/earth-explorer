const assert = require("node:assert/strict");
const { test } = require("node:test");
const { COMMANDS, parseInput, suggestCommands, helpText } = require("../../src/frontend/renderer/commands");

test("plain text and travel phrases search for a place", () => {
  for (const input of ["Paris", "show me Paris", "GO TO  Paris", " fly to Paris "]) {
    assert.deepEqual(parseInput(input), { name: "go", argument: "Paris", plain: input.trim() });
  }
  for (const input of ["/go Paris", "/GO  Paris"]) {
    assert.deepEqual(parseInput(input), { name: "go", argument: "Paris" });
  }
  assert.equal(parseInput("   "), null);
});

test("slash commands are never searched as places", () => {
  assert.deepEqual(parseInput("/zoom IN"), { name: "zoom", argument: "in" });
  for (const input of ["/bye", "/quit", "/exit"]) {
    assert.equal(parseInput(input).name, "bye");
  }
  assert.deepEqual(parseInput("/model"), { name: "model", argument: "" });
  for (const [input, name] of [["/models", "model"], ["/services", "services"], ["/tools", "tools"], ["/new", "new"], ["/switch", "switch"]]) {
    assert.deepEqual(parseInput(input), { name, argument: "" });
  }
  assert.deepEqual(parseInput("/model Ollama/qwen"), { name: "model", argument: "Ollama/qwen" });
  for (const input of ["/", "/nope", "/nope Paris"]) {
    assert.match(parseInput(input).error, /Unknown command/);
  }
  for (const input of ["/go", "/zoom", "/zoom sideways", "/bye now"]) {
    assert.match(parseInput(input).error, /^Usage: /);
  }
});

test("suggestions match the command being typed", () => {
  assert.equal(suggestCommands("/").length, COMMANDS.length);
  assert.deepEqual(suggestCommands("/h").map(({ text }) => text), ["/home", "/help"]);
  assert.deepEqual(suggestCommands("/go "), []);
  assert.deepEqual(suggestCommands("Paris"), []);
  for (const { name } of COMMANDS) {
    assert.ok(helpText().includes(`/${name}`));
  }
});
