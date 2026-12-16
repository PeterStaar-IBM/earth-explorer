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
  const server = createServer(async (request, response) => {
    response.setHeader("Content-Type", "application/json");
    const send = (status, body) => {
      response.statusCode = status;
      response.end(JSON.stringify(body));
    };
    if (request.url.startsWith("/locked") && request.headers.authorization !== `Bearer ${KEY}`) {
      send(401, { error: { message: "Bad key" } });
    } else if (request.url.endsWith("/models")) {
      send(200, { object: "list", data: [{ id: "small:latest" }, { id: "large" }] });
    } else {
      let body = "";
      for await (const chunk of request) body += chunk;
      const chat = JSON.parse(body);
      chats.push(chat);
      const question = chat.messages.at(-1).content;
      if (question === "fail") {
        send(400, { error: { message: `No tools for ${KEY}` } });
      } else if (question === "fly") {
        const call = { function: { name: "fly_to", arguments: '{"place":"Lyon, France"}' } };
        send(200, { choices: [{ message: { content: null, tool_calls: [call] } }] });
      } else {
        send(200, { choices: [{ message: { content: "<think>Hm.</think>\nHello" } }] });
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
  assert.deepEqual(detected.servers.map(({ name, detected, models }) => [name, detected, models]), [
    ["Ollama", true, ["Ollama/small:latest", "Ollama/large"]],
  ]);
  await backend.useModel("Ollama/large");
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

  const ask = (model, content) => backend.chat(model, [{ role: "user", content }]);
  assert.deepEqual(await ask("Gateway", "hi"), { reply: "Hello", place: null });
  assert.deepEqual(await ask("Local/large", "fly"), { reply: "", place: "Lyon, France" });
  assert.deepEqual(chats.map(({ model }) => model), ["small", "large"]);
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
  const renamed = await backend.saveServer("Work", { name: "Office", url: `${host}/locked`, model: "" });
  assert.equal(renamed.active, "Office/large");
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
  assert.deepEqual(removed.servers.map(({ name }) => name), ["Second"]);
});
