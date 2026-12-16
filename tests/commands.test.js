const assert = require("node:assert/strict");
const { test } = require("node:test");
const { COMMANDS, parseInput, suggestCommands, helpText } = require("../commands");

test("plain text and travel phrases search for a place", () => {
  for (const input of ["Paris", "show me Paris", "GO TO  Paris", " fly to Paris ", "/go Paris", "/GO  Paris"]) {
    assert.deepEqual(parseInput(input), { name: "go", argument: "Paris" }, input);
  }
  assert.equal(parseInput("   "), null);
});

test("slash commands are never searched as places", () => {
  assert.deepEqual(parseInput("/zoom IN"), { name: "zoom", argument: "in" });
  for (const input of ["/bye", "/quit", "/exit"]) {
    assert.equal(parseInput(input).name, "bye");
  }
  for (const input of ["/", "/nope", "/nope Paris"]) {
    assert.match(parseInput(input).error, /Unknown command/);
  }
  for (const input of ["/go", "/zoom", "/zoom sideways", "/bye now"]) {
    assert.match(parseInput(input).error, /^Usage: /);
  }
});

test("suggestions match the command being typed", () => {
  assert.equal(suggestCommands("/").length, COMMANDS.length);
  assert.deepEqual(suggestCommands("/h").map(({ name }) => name), ["home", "help"]);
  assert.deepEqual(suggestCommands("/go "), []);
  assert.deepEqual(suggestCommands("Paris"), []);
  for (const { name } of COMMANDS) {
    assert.ok(helpText().includes(`/${name}`));
  }
});
