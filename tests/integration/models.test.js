const assert = require("node:assert/strict");
const { once } = require("node:events");
const { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } = require("node:fs");
const { createServer } = require("node:http");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { startBackend } = require("../../src/frontend/main/backend-process");

const KEY = "secret-key-for-testing-1234";

test("models from the YAML file can be listed and used", { timeout: 30_000 }, async (t) => {
  const chats = [];
  const loads = [];
  let loaded = false;
  let stopped;
  const serverStopped = new Promise((resolve) => {
    stopped = resolve;
  });
  const server = createServer(async (request, response) => {
    response.setHeader("Content-Type", "application/json");
    const send = (status, body) => {
      response.statusCode = status;
      response.end(JSON.stringify(body));
    };
    if (request.url.startsWith("/locked") && request.headers.authorization !== `Bearer ${KEY}`) {
      send(401, { error: { message: "Bad key" } });
    } else if (request.url === "/api/version") {
      send(200, { version: "1" });
    } else if (request.url === "/api/ps") {
      send(200, { models: loaded ? [{ name: "large" }] : [] });
    } else if (request.url === "/api/generate") {
      let body = "";
      for await (const chunk of request) body += chunk;
      loads.push(JSON.parse(body));
      loaded = true;
      send(200, {});
    } else if (request.url === "/api/show") {
      let body = "";
      for await (const chunk of request) body += chunk;
      send(200, JSON.parse(body).model === "large"
        ? { capabilities: ["completion", "tools", "thinking"],
          thinking: { values: [false, true, "none", "low", "high"], default: "high" } }
        : { capabilities: ["embedding"] });
    } else if (request.url === "/studio/api/v1/models") {
      send(200, { models: [{ key: "large", type: "llm",
        capabilities: { vision: true, trained_for_tool_use: false, reasoning: { allowed_options: ["off", "on"], default: "on" } } }] });
    } else if (request.url.endsWith("/models")) {
      send(200, { object: "list", data: [{ id: "small:latest" }, { id: "large" }] });
    } else if (request.method === "GET") {
      send(404, {});
    } else {
      let body = "";
      for await (const chunk of request) body += chunk;
      const chat = JSON.parse(body);
      chats.push(chat);
      const question = chat.messages.at(-1).content;
      const stream = (...deltas) => {
        response.setHeader("Content-Type", "text/event-stream");
        for (const delta of deltas) {
          response.write(`data: ${JSON.stringify({ choices: [{ delta }] })}\n\n`);
        }
      };
      if (question === "fail") {
        send(400, { error: { message: `No tools for ${KEY}` } });
      } else if (question === "break") {
        stream({ content: "Half" });
        response.end('data: {"error":{"message":"Out of memory"}}\n\n');
      } else if (question === "endless") {
        stream({ content: "Once upon" });
        response.on("close", () => stopped());
      } else if (question === "whole") {
        send(200, { choices: [{ message: { content: "All at once" } }] });
      } else {
        stream({ reasoning: "Hm" }, { content: "<thi" }, { content: "nk>So.</th" }, { content: "ink>\n" }, { content: "Hé" }, { content: "llo" });
        response.end("data: [DONE]\n\n");
      }
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const host = `http://127.0.0.1:${server.address().port}`;

  const directory = mkdtempSync(path.join(tmpdir(), "earth-explorer-"));
  mkdirSync(path.join(directory, "config"));
  const file = path.join(directory, "config", "models.yaml");
  process.env.EARTH_EXPLORER_HOME = directory;
  process.env.EARTH_EXPLORER_TEST_KEY = KEY;
  process.env.EARTH_EXPLORER_OLLAMA_URL = `${host}/v1`;
  process.env.EARTH_EXPLORER_LM_STUDIO_URL = "http://127.0.0.1:1/v1";
  const backend = startBackend(path.resolve(__dirname, "..", ".."));
  t.after(async () => {
    backend.stop();
    await backend.closed;
    server.closeAllConnections();
    server.close();
    rmSync(directory, { recursive: true });
  });

  // Without a file, a local server is found and can be selected.
  const detected = await backend.models();
  assert.deepEqual(detected.servers.map(({ name, detected, models }) => [name, detected, models.map(({ name }) => name)]), [
    ["Ollama", true, ["Ollama/small:latest", "Ollama/large"]],
  ]);
  await backend.useModel("Ollama/large");
  // Adding one of its models keeps the server and the model in use.
  const single = await backend.saveServer(null, { name: "One", url: `${host}/v1`, model: "small" });
  assert.deepEqual([single.active, single.servers.map(({ name }) => name)], ["Ollama/large", ["One", "Ollama"]]);
  await backend.removeServer("One");
  assert.equal((await backend.models()).active, "Ollama/large");
  await backend.useModel(null);
  assert.equal((await backend.models()).active, null);

  writeFileSync(file, `
default: Gateway
models:
  - { name: Local, url: "${host}/v1/" }
  - { name: Gateway, url: "${host}/locked", model: small, api_key: "\${EARTH_EXPLORER_TEST_KEY}" }
  - { name: Typed key, url: "${host}/locked", model: large, api_key: ${KEY} }
  - { name: Wrong key, url: "${host}/locked", model: large, api_key: nope }
  - { name: No variable, url: "${host}/locked", model: large, api_key: "\${EARTH_EXPLORER_UNSET}" }
  - { name: Missing, url: "${host}/v1", model: other }
  - { name: Offline, url: "http://127.0.0.1:1/v1", model: any }
`);
  const listed = await backend.models();
  assert.equal(listed.active, "Gateway");
  assert.ok(!JSON.stringify(listed).includes(KEY), "keys stay in the backend");
  assert.deepEqual(listed.servers.map(({ name, key, ready }) => [name, key, ready]), [
    ["Local", "none", true],
    ["Gateway", "$EARTH_EXPLORER_TEST_KEY", true],
    ["Typed key", "••••1234", true],
    ["Wrong key", "••••", false],
    ["No variable", "$EARTH_EXPLORER_UNSET (not set)", false],
    ["Missing", "none", false],
    ["Offline", "none", false],
  ]);

  const ask = (model, content, onEvent, signal) =>
    backend.chat(model, [{ role: "user", content }], onEvent, null, signal);
  const events = [];
  const { turn, ...answer } = await ask("Gateway", "hi", (event) => events.push(event));
  assert.deepEqual(answer, { messages: [{ role: "assistant", content: "Héllo" }], status: "complete" });
  assert.deepEqual([turn.agent, turn.model, turn.question, turn.answer, turn.references], ["general", "Gateway", "hi", "Héllo", []]);
  assert.deepEqual(events, [
    { thinking: "Hm" }, { thinking: "So." }, { text: "Hé" }, { text: "llo" },
  ]);
  assert.deepEqual(chats.map(({ model }) => model), ["small"]);
  assert.equal((await ask("Gateway", "whole")).messages[0].content, "All at once");
  assert.equal(chats.at(-1).reasoning_effort, undefined);

  // Modes and thinking levels come from the server, and the chosen level is sent to it.
  const about = async (name) =>
    (await backend.models()).servers.flatMap(({ models }) => models).find((model) => model.name === name);
  const local = await about("Local/large");
  assert.deepEqual([local.modes, local.thinking],
    [["Tools", "Thinking"], { options: ["off", "low", "high"], default: "high", level: null }]);
  assert.equal((await about("Local/small:latest")).ready, false, "embedding models can't chat");
  assert.equal((await about("Gateway")).known, false);
  for (const [level, effort] of [["low", "low"], ["off", "none"], [null, undefined]]) {
    await backend.setThinking("Local/large", level);
    assert.equal((await about("Local/large")).thinking.level, level);
    await ask("Local/large", "hi");
    assert.equal(chats.at(-1).reasoning_effort, effort);
    assert.ok(chats.at(-1).tools.length > 1);
  }
  await assert.rejects(backend.setThinking("Local/large", "extreme"), /not valid/);

  // Preparing a model in Ollama loads it and lets it read the prompt. A question loads it when needed.
  loads.length = 0;
  chats.length = 0;
  const prepared = [];
  await backend.prepare("Local/large", "general", (entry) => prepared.push(entry.type));
  assert.deepEqual(prepared, ["system", "model_load", "warm_up", "warm_up"]);
  assert.deepEqual(loads, [{ model: "large", keep_alive: "30m" }]);
  await ask("Local/large", "hi");
  assert.equal(loads.length, 1, "the model is still loaded");
  assert.deepEqual(chats.map(({ messages }) => messages[0]), Array(3).fill(chats[2].messages[0]));
  assert.deepEqual(chats[0].tools, chats[2].tools);
  assert.deepEqual(chats.map((body) => body.max_tokens), [1, 1, undefined]);
  assert.equal(new Set(chats.map(({ messages }) => messages[1].content)).size, 3);
  loaded = false;
  const statuses = [];
  await ask("Local/large", "hi", ({ status }) => status && statuses.push(status));
  assert.deepEqual([loads.length, statuses[0]], [2, "Loading Local/large into memory…"]);
  // Other servers only report the prompt, because requests may cost money.
  chats.length = 0;
  prepared.length = 0;
  await backend.prepare("Gateway", "general", (entry) => prepared.push(entry.type));
  assert.deepEqual([prepared, chats.length], [["system"], 0]);
  await assert.rejects(backend.prepare("Gone"), /no longer available/);

  // Going through the agents quickly prepares only the last one, and a question to another agent comes first.
  const quickly = ["general", "geo", "documents"].map((agent) => backend.prepare("Local/large", agent, () => {}));
  const [first, second, third] = await Promise.allSettled(quickly);
  assert.deepEqual([first.status, second.status, third.status], ["rejected", "rejected", "fulfilled"]);
  assert.match(second.reason.message, /Another model or agent was chosen/);
  assert.match(chats.at(-1).messages[0].content, /You are the guide for documents/);
  const obsolete = backend.prepare("Local/large", "geo", () => {});
  const answered = backend.chat("Gateway", [{ role: "user", content: "Hello" }], () => {}, () => {}, undefined, null, { agent: "general" });
  await assert.rejects(obsolete, /A question came first/);
  await answered.catch(() => {});
  await backend.saveServer(null, { name: "Studio", url: `${host}/studio/v1` });
  const studio = await about("Studio/large");
  assert.deepEqual([studio.modes, studio.thinking],
    [["Vision", "Thinking"], { options: ["off", "on"], default: "on", level: null }]);
  await ask("Studio/large", "hi");
  assert.equal(chats.at(-1).tools, undefined, "tools are only sent to models that support them");

  // Tool results from an earlier model are left out for a model without tools.
  await backend.chat("Studio/large", [
    { role: "user", content: "wells" },
    { role: "assistant", content: "", tool_calls: [{ id: "a", type: "function", function: { name: "clear_map", arguments: "{}" } }] },
    { role: "tool", tool_call_id: "a", content: "{}" }, { role: "assistant", content: "Done" }, { role: "user", content: "hi" },
  ]);
  assert.deepEqual(chats.at(-1).messages.slice(1).map(({ content }) => content), ["wells", "Done", "hi"]);

  await assert.rejects(ask("Gateway", "break"), /Out of memory/);

  // Stopping a reply also stops the model server.
  // Another session can ask meanwhile, and is told that the model is busy.
  const controller = new AbortController();
  let begun;
  const writing = new Promise((resolve) => {
    begun = resolve;
  });
  const endless = assert.rejects(ask("Gateway", "endless", begun, controller.signal), /stopped/);
  await writing;
  const meanwhile = [];
  assert.equal((await ask("Gateway", "hi", (event) => meanwhile.push(event))).messages[0].content, "Héllo");
  assert.match(meanwhile[0].status, /another session/);
  controller.abort(new Error("The reply was stopped."));
  await endless;
  await serverStopped;
  await assert.rejects(ask("Gateway", "fail"), (error) =>
    /No tools for/.test(error.message) && !error.message.includes(KEY));
  await assert.rejects(ask("Gone", "hi"), /no longer available/);

  writeFileSync(file, "models:\n  - name: [");
  await assert.rejects(backend.models(), /not valid YAML near line/);
  writeFileSync(file, "models:\n  - { name: A, url: localhost }");
  await assert.rejects(backend.models(), /needs a URL such as/);

  // Changes made in the app keep the comments and the saved key.
  writeFileSync(file, "# My servers\nmodels:\n  # Work\n  - name: Work\n    url: http://127.0.0.1:1/v1\n");
  await backend.saveServer("Work", { name: "Work", url: `${host}/locked`, api_key: KEY });
  await backend.useModel("Work/large");
  await backend.setThinking("Work/large", "low");
  const renamed = await backend.saveServer("Work", { name: "Office", url: `${host}/locked`, model: "" });
  assert.equal(renamed.active, "Office/large");
  assert.equal(renamed.servers[0].models[1].thinking.level, "low");
  assert.equal(renamed.servers[0].key, "••••1234");
  assert.match(readFileSync(file, "utf8"), /# My servers[^]*# Work[^]*name: Office/);
  assert.equal(statSync(file).mode & 0o077, 0, "only the owner can read the file");

  const added = await backend.saveServer(null, { name: "Second", url: `${host}/v1`, model: "small", api_key: "" });
  assert.deepEqual(added.servers.map(({ name }) => name), ["Office", "Second"]);
  await assert.rejects(backend.saveServer(null, { name: "second", url: host }), /same name/);
  await assert.rejects(backend.saveServer(null, { name: "", url: host }), /needs text for name/);
  await assert.rejects(backend.saveServer(null, { name: "X", url: "nope" }), /needs a URL/);
  const removed = await backend.removeServer("Office");
  assert.equal(removed.active, null);
  assert.doesNotMatch(readFileSync(file, "utf8"), /thinking/);
  assert.deepEqual(removed.servers.map(({ name }) => name), ["Second", "Ollama"]);
});
