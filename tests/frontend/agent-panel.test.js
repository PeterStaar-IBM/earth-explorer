const assert = require("node:assert/strict");
const { test } = require("node:test");
const { agentLabel, choiceState, editedSettings, findAgent, toolState } = require("../../src/frontend/renderer/panels/agent-panel");
const { helpText, openedView, parseInput, suggestCommands } = require("../../src/frontend/renderer/commands");

const agents = [["general", "General"], ["documents", "Documents"], ["geo", "Maps"]].map(([id, title]) => ({ id, title }));

test("/agents takes a number, an ID, a title or a part that only one agent has", () => {
  const found = (wanted) => findAgent(agents, wanted).agent?.id ?? null;
  assert.deepEqual(["2", "geo", "GEO", "Documents", "doc", "gen", " general "].map(found),
    ["documents", "geo", "geo", "documents", "documents", "general", "general"]);
  for (const wrong of ["0", "4", "99", "e", "atlas", "-1"]) {
    assert.equal(found(wrong), null, wrong);
    assert.match(findAgent(agents, wrong).problem, /Choose one from the list/);
  }
  assert.match(findAgent(agents, "ge").problem, /Several agents match 'ge'/);
  assert.match(findAgent(agents, "atlas").problem, /No agent matches 'atlas'/);
});

test("/agent is another name for /agents, and both are suggested and explained", () => {
  assert.deepEqual(parseInput("/agents"), { name: "agents", argument: "" });
  assert.deepEqual(parseInput("/agent Maps"), { name: "agents", argument: "Maps" });
  assert.ok(suggestCommands("/ag").some(({ text }) => text === "/agents"));
  assert.ok(suggestCommands("/agent").some(({ text }) => text === "/agents"));
  assert.match(helpText("agents"), /^\/agents \[name or number\]: /);
  assert.equal(helpText("agent"), helpText("agents"));
  assert.equal(openedView("/agents"), "Agents");
  assert.equal(openedView("/agents geo"), null);
});

test("the line of the session has the model that really answers", () => {
  assert.equal(agentLabel({ settings: { model: "chat" } }, "Gateway"), "Gateway");
  assert.equal(agentLabel({ settings: { model: "Own" } }, "Gateway"), "Own");
  assert.equal(agentLabel(null, "Gateway"), "Gateway");
});

test("only what was changed is saved, and a built-in value is taken out of the file", () => {
  const agent = {
    settings: { instructions: "Cite.", model: "Own", thinking: null, tool_groups: ["web"] },
    built_in: { instructions: "", model: "chat", thinking: null, tool_groups: ["*"] },
  };
  assert.deepEqual(editedSettings({ ...agent.settings }, agent), {});
  assert.deepEqual(editedSettings({ instructions: "", model: "Own", thinking: "low", tool_groups: [] }, agent),
    { instructions: null, thinking: "low", tool_groups: [] });
  // The name of an agent of the user has no built-in value to go back to.
  const own = { settings: { ...agent.settings, title: "Wells", about: "For wells" }, built_in: agent.built_in };
  assert.deepEqual(editedSettings({ title: "Oil wells", about: "", instructions: "Cite." }, own), { title: "Oil wells", about: "" });
});

test("the card says what an agent has of each group, and why something doesn't work", () => {
  const tool = (name, granted = true, reason = null) => ({ name, title: name.toUpperCase(), granted, reason: granted ? reason : "This agent doesn't have it." });
  const state = (...tools) => toolState(["a", "b"], [...tools, tool("other", true, "Off.")]);
  assert.deepEqual(state(tool("a"), tool("b")), { state: "on", note: "" });
  assert.deepEqual(state(tool("a", false), tool("b", false)), { state: "off", note: "" });
  assert.deepEqual(state(tool("a"), tool("b", false)), { state: "some", note: "Without B." });
  assert.deepEqual(state(tool("a"), tool("b", true, "Turn on Web.")), { state: "some", note: "B: Turn on Web." });
  assert.deepEqual(state(tool("a", true, "Turn on Web."), tool("b", true, "Turn on Web.")), { state: "blocked", note: "Turn on Web." });
  assert.deepEqual(state(tool("a", false), tool("b", true, "Off.")), { state: "blocked", note: "Without A. B: Off." });

  const save = { id: "save", tools: ["a"] };
  assert.equal(choiceState(save, ["save"], [tool("a")]).state, "on");
  assert.equal(choiceState(save, null, [tool("a")]).state, "on");
  assert.equal(choiceState(save, [], [tool("a")]).state, "off");
  // Chosen, without the tool that does it.
  assert.equal(choiceState(save, ["save"], [tool("a", false)]).state, "off");
});
