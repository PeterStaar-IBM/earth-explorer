const assert = require("node:assert/strict");
const { once } = require("node:events");
const { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } = require("node:fs");
const { createServer } = require("node:http");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { startBackend } = require("../backend-process");

const KEY = "secret-key-for-testing-1234";

test("models from the YAML file can be listed and used", { timeout: 30_000 }, async (t) => {
  const chats = [];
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
      } else if (chat.messages.at(-1).role === "tool") {
        stream({ content: chat.messages.at(-2).tool_calls[0].function.arguments });
        response.end("data: [DONE]\n\n");
      } else if (question === "fly") {
        const part = (index, fn) => ({ tool_calls: [{ index, function: fn }] });
        stream(part(0, { name: "fly_to", arguments: '{"place":' }), part(0, { arguments: '"Lyon, France"}' }));
        response.end("data: [DONE]\n\n");
      } else if (question === "break") {
        stream({ content: "Half" });
        response.end('data: {"error":{"message":"Out of memory"}}\n\n');
      } else if (question === "endless") {
        stream({ content: "Once upon" });
        response.on("close", () => stopped());
      } else if (question === "whole") {
        send(200, { choices: [{ message: { content: "All at once" } }] });
      } else {
        stream({ reasoning: "Hm" }, { content: "<thi" }, { content: "nk>Hm.</think>\n" }, { content: "Hé" }, { content: "llo" });
        response.end("data: [DONE]\n\n");
      }
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const host = `http://127.0.0.1:${server.address().port}`;

  const directory = mkdtempSync(path.join(tmpdir(), "earth-explorer-"));
  const file = path.join(directory, "models.yaml");
  process.env.EARTH_EXPLORER_MODELS_FILE = file;
  process.env.EARTH_EXPLORER_TEST_KEY = KEY;
  process.env.EARTH_EXPLORER_OLLAMA_URL = `${host}/v1`;
  process.env.EARTH_EXPLORER_LM_STUDIO_URL = "http://127.0.0.1:1/v1";
  const backend = startBackend(path.resolve(__dirname, ".."));
  t.after(() => {
    backend.stop();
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

  const ask = (model, content, onEvent) => backend.chat(model, [{ role: "user", content }], onEvent);
  const events = [];
  assert.deepEqual(await ask("Gateway", "hi", (event) => events.push(event)), { reply: "Héllo" });
  assert.deepEqual(events, [{ thinking: true }, { text: "Hé" }, { text: "llo" }]);
  events.length = 0;
  const flown = await ask("Local/large", "fly", (event) => events.push(event));
  assert.deepEqual(events[0], { place: "Lyon, France" }, "the globe moves before the answer is written");
  assert.deepEqual(flown, { reply: '{"place": "Lyon, France"}' });
  assert.deepEqual(chats.map(({ model }) => model), ["small", "large", "large"]);
  assert.equal((await ask("Gateway", "whole")).reply, "All at once");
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
    assert.equal(chats.at(-1).tools.length, 1);
  }
  await assert.rejects(backend.setThinking("Local/large", "extreme"), /not valid/);
  await backend.saveServer(null, { name: "Studio", url: `${host}/studio/v1` });
  const studio = await about("Studio/large");
  assert.deepEqual([studio.modes, studio.thinking],
    [["Vision", "Thinking"], { options: ["off", "on"], default: "on", level: null }]);
  await ask("Studio/large", "hi");
  assert.equal(chats.at(-1).tools, undefined, "tools are only sent to models that support them");

  await assert.rejects(ask("Gateway", "break"), /Out of memory/);

  // Stopping a reply also stops the model server.
  await assert.rejects(ask("Gateway", "endless", () => backend.stopChat()), /stopped/);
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
