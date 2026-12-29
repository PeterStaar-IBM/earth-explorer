const assert = require("node:assert/strict");
const { once } = require("node:events");
const { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, writeFileSync } = require("node:fs");
const { createServer } = require("node:http");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { startBackend } = require("../../src/frontend/main/backend-process");
const { tableName, viewerAddress } = require("../../src/frontend/renderer/panels/library-panel");
const { viewerFile } = require("../../src/frontend/main/viewer-protocol");

const PAGE = `<!DOCTYPE html><html><head><title>Ages of the Earth - Test</title></head><body>
<nav><ul><li>Main page</li><li>Random article</li></ul></nav>
<main>
  <h1>Ages of the Earth</h1>
  <p>The <a href="/wiki/Jurassic">Jurassic</a> came after the Triassic.<sup>[3]</sup></p>
  <h2>Periods <span class="mw-editsection">[edit]</span></h2>
  <table>
    <tr><th>Period</th><th>Start, million years ago</th></tr>
    <tr><td>Cretaceous</td><td>145</td></tr>
    <tr><td>Jurassic</td><td>201.4</td></tr>
    <tr><td>Triassic</td><td>251.9</td></tr>
  </table>
  <script>alert(1)</script>
</main>
<footer>Footer text</footer>
</body></html>`;

test("Wikidata queries, web search and web pages become tables and documents", { timeout: 120_000 }, async (t) => {
  const chats = [];
  let script = [];
  const searches = [];
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const chunk of request) body += chunk;
    const url = new URL(request.url, "http://localhost");
    const send = (value, status = 200) => {
      response.writeHead(status, { "Content-Type": "application/json" });
      response.end(JSON.stringify(value));
    };
    if (url.pathname === "/sparql") {
      const query = new URLSearchParams(body).get("query") ?? "";
      if (query.includes("broken")) {
        response.writeHead(400, { "Content-Type": "text/plain" });
        response.end("SPARQL-QUERY: ...\njava.util.concurrent.ExecutionException: org.openrdf.query.MalformedQueryException: Encountered \"}\" at line 1, column 30.\n\tat java...");
        return;
      }
      if (query.includes("mwapi")) {
        const property = query.includes("srnamespace");
        send({ head: { vars: ["item", "itemLabel", "itemDescription"] }, results: { bindings: [{
          item: { type: "uri", value: `http://www.wikidata.org/entity/${property ? "P580" : "Q4005761"}` },
          itemLabel: { type: "literal", value: property ? "start time" : "geochronological unit" },
        }] } });
        return;
      }
      const number = (value) => ({ type: "literal", datatype: "http://www.w3.org/2001/XMLSchema#decimal", value });
      const date = (value) => ({ type: "literal", datatype: "http://www.w3.org/2001/XMLSchema#dateTime", value });
      send({ head: { vars: ["unit", "unitLabel", "start", "place", "end", "named"] }, results: { bindings: [
        { unit: { type: "uri", value: "http://www.wikidata.org/entity/Q2702" }, unitLabel: { type: "literal", value: "Jurassic" },
          start: number("-201400000"), place: { type: "literal", datatype: "http://www.opengis.net/ont/geosparql#wktLiteral", value: "Point(7.1 46.5)" },
          end: date("-145000000-01-01T00:00:00Z"), named: date("1829-01-01T00:00:00Z") },
        { unit: { type: "uri", value: "http://www.wikidata.org/entity/Q44133" }, unitLabel: { type: "literal", value: "Cretaceous" },
          start: number("-145000000"), end: date("-66000000-01-01T00:00:00Z") },
      ] } });
    } else if (url.pathname === "/w/api.php") {
      searches.push(url.searchParams.get("srsearch"));
      send({ query: { search: [{ title: "Geologic time scale", snippet: "The <span class=\"searchmatch\">geologic</span> time &amp; scale" }] } });
    } else if (url.pathname === "/searx/search") {
      searches.push(url.searchParams.get("q"));
      send({ results: [{ title: "A page", url: "https://example.org/page", content: "Snippet" }] });
    } else if (url.pathname === "/page.html") {
      response.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      response.end(PAGE);
    } else if (url.pathname === "/moved") {
      response.writeHead(302, { Location: "/page.html" });
      response.end();
    } else if (url.pathname === "/file.docx") {
      response.writeHead(200, { "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document" });
      response.end("PK");
    } else if (url.pathname === "/v1/chat/completions") {
      const chat = JSON.parse(body);
      chats.push(chat);
      const step = script.shift() ?? { content: "Finished" };
      // A model that takes its time, so that the test can act while it works.
      if (step.delay) await new Promise((resolve) => setTimeout(resolve, step.delay));
      const calls = step.calls?.map(([name, args], index) => ({
        index, id: `call${chats.length}${index}`, function: { name, arguments: JSON.stringify(args) },
      }));
      response.writeHead(200, { "Content-Type": "text/event-stream" });
      response.end(`data: ${JSON.stringify({ choices: [{ delta: { content: step.content, tool_calls: calls } }] })}\n\ndata: [DONE]\n\n`);
    } else {
      send(url.pathname === "/v1/models" ? { data: [{ id: "m" }] } : {}, 404);
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const host = `http://127.0.0.1:${server.address().port}`;

  const directory = mkdtempSync(path.join(tmpdir(), "earth-explorer-documents-"));
  mkdirSync(path.join(directory, "config"));
  const servicesFile = path.join(directory, "config", "services.yaml");
  writeFileSync(path.join(directory, "config", "models.yaml"), `models:\n  - { name: Test, url: "${host}/v1", model: m }\n`);
  writeFileSync(servicesFile, "# Mine\n");
  Object.assign(process.env, {
    EARTH_EXPLORER_HOME: directory,
    EARTH_EXPLORER_OLLAMA_URL: "http://127.0.0.1:1/v1",
    EARTH_EXPLORER_LM_STUDIO_URL: "http://127.0.0.1:1/v1",
    EARTH_EXPLORER_WIKIDATA_URL: `${host}/sparql`,
    EARTH_EXPLORER_WEB_SEARCH_URL: `${host}/w/api.php`,
    EARTH_EXPLORER_TEST_LOCAL_PAGES: "1",
  });
  const backend = startBackend(path.resolve(__dirname, "..", ".."));
  t.after(async () => {
    backend.stop();
    await backend.closed;
    server.closeAllConnections();
    server.close();
    // Test folders are moved aside, not deleted.
    renameSync(directory, `${directory}-done`);
  });

  async function ask(calls) {
    script = [{ calls }];
    const { messages } = await backend.chat("Test", [{ role: "user", content: "geological ages" }], () => {});
    return messages.filter(({ role }) => role === "tool").map(({ content }) => JSON.parse(content));
  }

  // SPARQL: ids are looked up, and the rows become a table with types, links and coordinates.
  const sparql = "SELECT ?unit ?unitLabel ?start ?place WHERE { ?unit wdt:P31/wdt:P279* wd:Q4005761 }";
  const [ids, ages, again, broken, missing, both] = await ask([
    ["query_wikidata", { find: "geochronological unit" }],
    ["query_wikidata", { sparql, title: "Geological ages" }],
    ["query_wikidata", { sparql }],
    ["query_wikidata", { sparql: "SELECT broken" }],
    ["query_wikidata", {}],
    ["query_wikidata", { find: "age", sparql }],
  ]);
  assert.deepEqual([ids.items[0].id, ids.properties[0].id], ["Q4005761", "P580"]);
  // Dates too old to be dates become years, and the model is told so. Others stay dates.
  assert.deepEqual(ages.columns, ["unit", "unitLabel", "start", "end", "named", "latitude", "longitude", "url"]);
  assert.deepEqual(ages.rows[0], ["Q2702", "Jurassic", -201400000, -145000000, "1829-01-01", 46.5, 7.1, "https://www.wikidata.org/wiki/Q2702"]);
  assert.deepEqual(ages.rows[1].slice(4, 7), [null, null, null]);
  assert.match(ages.years, /^end: the year/);
  assert.equal(again.asset_id, ages.asset_id);
  assert.match(broken.error, /can't read this query.*line 1, column 30/);
  assert.match(missing.error, /sparql/);
  assert.match(both.error, /Not both/);
  const [keyword] = await ask([["query_tables", { assets: [ages.asset_id], sql: "SELECT end FROM t1" }]]);
  assert.match(keyword.error, /double quotes: "end"/);
  const saved = (await backend.assets()).assets.find(({ title }) => title === "Geological ages");
  const types = Object.fromEntries(saved.versions[0].columns.map(({ name, type }) => [name, type]));
  assert.deepEqual([types.start, types.end, types.named], ["DOUBLE", "DOUBLE", "DATE"]);

  // Search: Wikipedia without a key, or a SearXNG server, chosen by its URL.
  const [wiki] = await ask([["search_web", { query: "geologic time scale" }]]);
  assert.deepEqual(wiki.results[0], {
    title: "Geologic time scale", url: `${host}/wiki/Geologic_time_scale`, snippet: "The geologic time & scale",
  });
  assert.match(wiki.note, /Only Wikipedia/);
  await backend.saveService("web_search", { url: `${host}/searx/search`, key: "secret-key" });
  const [searx] = await ask([["search_web", { query: "ages" }]]);
  assert.equal(searx.searched_with, "SearXNG");
  const service = (await backend.services()).services.find(({ id }) => id === "web_search");
  assert.equal(service.key, "saved in the settings file");
  assert.doesNotMatch(JSON.stringify(await backend.services()), /secret-key/);
  assert.match(readFileSync(servicesFile, "utf8"), /# Mine/);
  await assert.rejects(backend.saveService("web_pages", { url: "https://example.org" }), /no URL/);

  // Web pages: converted with Docling, saved as DCLX with the page, without the menus around the content.
  const [page] = await ask([["read_webpage", { url: `${host}/moved` }]]);
  assert.equal(page.title, "Ages of the Earth - Test");
  assert.deepEqual(page.outline, ["Periods"]);
  assert.deepEqual(page.tables, [{ table: 1, page: null, rows: 3, columns: 2, caption: null, header: ["Period", "Start, million years ago"] }]);
  assert.match(page.start, /^# Ages of the Earth\nThe Jurassic came after the Triassic\.\n\n## Periods\n\nPeriod \| Start/);
  assert.doesNotMatch(page.start, /Main page|Footer|alert|\[3\]|edit/);
  const document = page.document_id;

  const [found2, part2, table2, saved2, reused2, refused2, docx2, local2, listed2] = await ask([
    ["read_document", { document, find: "jurassic" }],
    ["read_document", { document }],
    ["read_document", { document, table: 1 }],
    ["read_document", { document, table: 1, save_as: "Periods" }],
    ["read_webpage", { url: `${host}/moved` }],
    ["read_webpage", { url: "file:///etc/hosts" }],
    ["read_webpage", { url: `${host}/file.docx` }],
    ["read_webpage", { url: "http://10.0.0.1/" }],
    ["list_assets", {}],
  ]);
  assert.equal(found2.passages.length, 1);
  assert.match(found2.passages[0], /Jurassic came.*Jurassic \| 201.4/s);
  assert.deepEqual([part2.part, part2.parts], [1, 1]);
  assert.deepEqual(table2.rows[1], ["Jurassic", "201.4"]);
  assert.deepEqual(saved2.first_rows[1], ["Jurassic", 201.4]);
  assert.equal(reused2.document_id, document);
  assert.match(reused2.read, /minute|just now/);
  assert.match(refused2.error, /http/);
  assert.match(docx2.error, /not a web page or a PDF.*\/library add/);
  assert.match(local2.error, /local network/);
  assert.deepEqual([listed2.documents.length, listed2.documents[0].tables], [1, 1]);
  assert.ok(listed2.tables.some(({ title }) => title === "Periods"));

  // The library in the app: the DCLX file, a view without scripts, and a table saved from it.
  const library = await backend.library();
  assert.equal(library.assets.length, 1);
  const [entry] = library.assets;
  assert.deepEqual([entry.kind, entry.origin.url, entry.versions[0].tables], ["unstructured", `${host}/moved`, 1]);
  const folder = path.join(directory, "assets", entry.id, "v1");
  assert.ok(existsSync(path.join(folder, "document.dclx")));
  // The DCLX file is the only copy: no Docling JSON next to it.
  assert.deepEqual(readdirSync(folder), ["document.dclx"]);
  assert.ok(readFileSync(path.join(folder, "document.dclx")).subarray(0, 2).equals(Buffer.from("PK")));
  assert.ok(!(await backend.assets()).assets.some(({ id }) => id === entry.id));
  // The viewer gets the DCLX file itself. A web page has no page images, so it opens for reading.
  const view = await backend.viewDocument(document);
  assert.deepEqual([view.name, view.pages, view.tables.length], ["Ages of the Earth - Test.dclx", 0, 1]);
  assert.ok(Buffer.from(view.data, "base64").equals(readFileSync(path.join(folder, "document.dclx"))));
  const { reference } = await backend.documentTable(document, 1, "Periods from the library");
  assert.match(reference, /_v1$/);
  await assert.rejects(backend.documentTable(document, 9, "Nothing"), /no table 9/);
  await assert.rejects(backend.viewDocument(ages.asset_id), /no longer here/);
  await assert.rejects(backend.addDocument("http://169.254.169.254/latest"), /local network/);
  const added = await backend.addDocument(`${host}/page.html`);
  assert.equal(added.assets.length, 2);
  const left = await backend.deleteDocument(entry.id, 1);
  assert.deepEqual(left.assets.map(({ origin }) => origin.url), [`${host}/page.html`]);
  assert.ok(existsSync(path.join(directory, "trash")));

  // The model learns when to use them.
  const system = chats.at(-1).messages[0].content;
  assert.match(system, /query_wikidata/);
  assert.match(system, /search_web/);
  assert.doesNotMatch(system, /On screen now/);

  // The document or table open left of the chat: "this document" means it. The title comes from the library.
  const told = async (screen) => {
    await backend.chat("Test", [{ role: "user", content: "who wrote this?" }], () => {}, null, undefined, screen);
    return chats.at(-1).messages[0].content;
  };
  const ready = (view, mode, fields) => ({ v: 1, view, mode, status: "ready", ...fields });
  const shown = `${left.assets[0].id.slice(0, 8)}_v1`;
  assert.match(await told(ready("library", "document", { document: shown })),
    new RegExp(`reading the document "${left.assets[0].title}" \\(document_id ${shown}\\)\\. .*read_document`));
  assert.match(await told(ready("assets", "table", { asset: ages.asset_id })),
    new RegExp(`the table ".*" \\(asset_id ${ages.asset_id}, \\d+ rows\\)`));
  // A document that was deleted, or a reference of the other kind, is not there: the model is told so, and to ask.
  for (const screen of [ready("library", "document", { document }), ready("library", "document", { document: ages.asset_id }),
    ready("assets", "table", { asset: shown })]) {
    assert.match(await told(screen), /On screen now, the user had a .* that is no longer .* ask which one/);
  }
  // A payload that breaks the contract, or the shape from before version 1, says nothing.
  for (const screen of [ready("library", "document", { document: 7 }), { document: shown }, { table: ages.asset_id }, "x"]) {
    assert.doesNotMatch(await told(screen), /On screen now/);
  }

  // Three collections. The open collection is "this collection", by its whole ID, in the very first request; after
  // Back, no collection is named (plan of the chat's screen context, step 3). A name like an ID is refused (§11 R2);
  // test_collections.py covers older collections that have one.
  const ocr = await backend.changeCollection({ action: "new", name: "ocr-models" });
  const oil = await backend.changeCollection({ action: "new", name: "Oil & Gas papers and reports" });
  await assert.rejects(backend.changeCollection({ action: "new", name: ocr.id }), /named like an ID/);
  const decoy = await backend.changeCollection({ action: "new", name: "Decoy" });
  await backend.changeCollection({ action: "add", collection: ocr.id, ids: [shown] });
  await backend.changeCollection({ action: "add", collection: decoy.id, ids: [ages.asset_id] });
  await backend.changeCollection({ action: "add", collection: oil.id, ids: [ages.asset_id] });
  const before = chats.length;
  script = [{ calls: [["list_assets", { collection_id: ocr.id }]] }];
  const opened = await told(ready("collections", "detail", { collection_id: ocr.id }));
  const first = chats[before].messages[0].content;
  assert.match(first, new RegExp(`viewing the collection "ocr-models" \\(collection_id ${ocr.id}, 1 document, 0 tables\\)`));
  assert.match(first, /"This collection" means this one/);
  for (const other of [oil.id, decoy.id, "Oil & Gas"]) {
    assert.equal(first.includes(other), false, other);
  }
  // The model's step after the tool keeps the same note, and the tool gave only ocr-models' member.
  assert.equal(opened, first);
  const members = JSON.parse(chats.at(-1).messages.find(({ role }) => role === "tool").content);
  assert.deepEqual(members.documents.map(({ document_id }) => document_id), [shown]);
  assert.deepEqual(members.tables, []);
  assert.equal(members.collection.collection_id, ocr.id);
  // Back to the list: no collection is selected, and none is named.
  const listed = await told(ready("collections", "list", {}));
  assert.match(listed, /browsing the list of collections\. No collection is selected/);
  for (const id of [ocr.id, oil.id, decoy.id]) {
    assert.equal(listed.includes(id), false);
  }
  // Moved to the trash by its whole ID: ocr-models goes, the others stay.
  await backend.changeCollection({ action: "delete", collection: ocr.id });
  assert.deepEqual((await backend.collections()).collections.map(({ id }) => id).sort(), [oil.id, decoy.id].sort());
  assert.match(await told(ready("collections", "detail", { collection_id: ocr.id })), /no longer in the library/);

  // One answer keeps the screen of its question in every step, even when the catalogue changes meanwhile; the tool
  // results tell the model what changed (step 6).
  const noteOf = (chat) => chat.messages[0].content;
  let start = chats.length;
  script = [{ calls: [["list_collections", {}]], delay: 300 }];
  const renaming = backend.chat("Test", [{ role: "user", content: "what is in this collection?" }], () => {}, null, undefined,
    ready("collections", "detail", { collection_id: oil.id }));
  while (chats.length === start) await new Promise((resolve) => setTimeout(resolve, 10));
  await backend.changeCollection({ action: "rename", collection: oil.id, name: "Oil and gas" });
  await renaming;
  const steps = chats.slice(start);
  assert.equal(steps.length, 2);
  assert.equal(noteOf(steps[1]), noteOf(steps[0]));
  assert.match(noteOf(steps[1]), /collection "Oil & Gas papers and reports"/);
  assert.match(steps[1].messages.find(({ role }) => role === "tool").content, /"name": ?"Oil and gas"/);

  // Two sessions answer at once, each with its own screen, in each of its steps.
  start = chats.length;
  script = [{ calls: [["list_collections", {}]], delay: 200 }, { calls: [["list_collections", {}]], delay: 200 }];
  await Promise.all([oil, decoy].map((collection) => backend.chat("Test", [{ role: "user", content: "this one?" }],
    () => {}, null, undefined, ready("collections", "detail", { collection_id: collection.id }))));
  const notes = chats.slice(start).map(noteOf);
  assert.equal(notes.length, 4);
  assert.equal(notes.filter((note) => note.includes(oil.id)).length, 2);
  assert.equal(notes.filter((note) => note.includes(`collection_id ${decoy.id}`)).length, 2);
  assert.ok(notes.every((note) => !(note.includes(oil.id) && note.includes(`collection_id ${decoy.id}`))));
  // /services checks a search with "earth".
  assert.deepEqual(searches.filter((query) => query !== "earth"), ["geologic time scale", "ages"]);
});

test("a table of a document is named after its caption or its columns", () => {
  assert.equal(tableName("Ages", { table: 2, caption: "Periods", header: [] }), "Periods");
  assert.equal(tableName("Ages", { table: 2, caption: null, header: ["Period", "Start", "0"] }), "Ages — Period, Start");
  assert.equal(tableName("Ages", { table: 3, caption: null, header: ["0", "1"] }), "Ages — table 3");
});

test("documents with page images open on their pages, others for reading", () => {
  const panes = (pages, show) => new URL(viewerAddress(pages, show)).searchParams;
  assert.equal(panes(8).get("panes"), "original");
  assert.equal(panes(8, "text").get("panes"), "preview");
  assert.equal(panes(8, "both").get("panes"), "original,preview");
  assert.equal(panes(0).get("panes"), "preview");
  assert.equal(panes(0, "both").get("panes"), "preview");
  assert.deepEqual(["source", "header", "editing", "demo"].map((name) => panes(0).get(name)), ["embed", "hide", "never", "never"]);
  assert.match(viewerAddress(0), /^doclang-viewer:\/\/viewer\/index\.html\?/);
});

test("the viewer protocol serves only the viewer's folder", () => {
  const root = path.join(path.sep, "app", "vendor", "doclang-viewer");
  assert.equal(viewerFile("doclang-viewer://viewer/index.html?source=embed", root), path.join(root, "index.html"));
  assert.equal(viewerFile("doclang-viewer://viewer/", root), path.join(root, "index.html"));
  assert.equal(viewerFile("doclang-viewer://viewer/vendor/katex/katex.min.js", root), path.join(root, "vendor", "katex", "katex.min.js"));
  // The URL parser removes "..", so this stays in the folder.
  assert.equal(viewerFile("doclang-viewer://viewer/../../etc/passwd.js", root), path.join(root, "etc", "passwd.js"));
  assert.equal(viewerFile("doclang-viewer://viewer/%2e%2e/%2e%2e/main.js", root), path.join(root, "main.js"));
  // Encoded slashes are only decoded after parsing: those would leave the folder.
  for (const address of [
    "doclang-viewer://viewer/..%2f..%2fmain.js", "doclang-viewer://other/index.html", "file:///app/index.html",
    "doclang-viewer://viewer/COMMIT", "doclang-viewer://viewer/%E0%A4%A", "not a url",
  ]) {
    assert.equal(viewerFile(address, root), null, address);
  }
});
