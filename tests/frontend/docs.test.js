// The documents in docs/ must name every command and every IPC channel. tests/backend/test_docs.py checks the rest.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { COMMANDS } = require("../../src/frontend/renderer/commands");

const root = path.join(__dirname, "..", "..");
const read = (...parts) => readFileSync(path.join(root, ...parts), "utf8");

// The channels that main.js answers: handle("x:y", …), and the backend methods that it passes on in one loop.
function channels() {
  const main = read("src", "frontend", "main", "main.js");
  const named = [...main.matchAll(/handle\("([a-zA-Z]+:[a-zA-Z]+)"/g)].map((match) => match[1]);
  const loop = main.match(/for \(const method of (\[[^\]]+\])\) \{\s*handle\(`backend:\$\{method\}`/);
  assert.ok(loop, "main.js no longer passes backend methods on in a loop: update this test");
  return [...named, ...JSON.parse(loop[1]).map((method) => `backend:${method}`)];
}

test("every command is in docs/commands.md", () => {
  const text = read("docs", "commands.md");
  assert.ok(COMMANDS.length >= 15);
  assert.deepEqual(COMMANDS.filter(({ name }) => !text.includes(`\`/${name}`)).map(({ name }) => name), []);

  const subcommands = COMMANDS.flatMap(({ name, subcommands = [] }) => subcommands.map((sub) => `/${name} ${sub.name}`));
  assert.ok(subcommands.length >= 3);
  assert.deepEqual(subcommands.filter((usage) => !text.includes(`\`${usage}`)), []);
});

test("every IPC channel is in docs/api.md, and the preload uses only those", () => {
  const known = channels();
  assert.ok(known.length > 30);
  const text = read("docs", "api.md");
  assert.deepEqual(known.filter((channel) => !text.includes(`| \`${channel}\` |`)), []);
  const preload = read("src", "frontend", "main", "preload.js");
  const used = [...preload.matchAll(/ipcRenderer\.invoke\("([^"]+)"/g)].map((match) => match[1]);
  assert.deepEqual(used.filter((channel) => !known.includes(channel)), []);
  assert.deepEqual(known.filter((channel) => !used.includes(channel)), []);
});
