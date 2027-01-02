const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { once } = require("node:events");
const { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } = require("node:fs");
const { createServer } = require("node:http");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { startBackend } = require("../../src/frontend/main/backend-process");
const { createSessionLog } = require("../../src/frontend/main/session-log");
const { createSessionRecorder } = require("../../src/frontend/main/session-recorder");

const AREA = {
  lat: "9", lon: "8", display_name: "Nigeria", osm_type: "relation", osm_id: 192787,
  class: "boundary", type: "administrative", addresstype: "country", importance: 0.8, extratags: { wikidata: "Q1033" },
  geojson: { type: "Polygon", coordinates: [[[3, 4], [14, 4], [14, 13], [3, 4]]] },
};
// A region, with a corner of its bounding box outside the border.
const STATE = { ...AREA, display_name: "Delta State", osm_id: 5, addresstype: "state" };
const HOTEL = { lat: "9.04", lon: "7.5", display_name: "The Wells Hotel, Abuja", class: "tourism", type: "hotel", importance: 0.1 };

test("a model can use tools in several steps", { timeout: 60_000 }, async (t) => {
  const chats = [];
  const queries = [];
  let script = [];
  let busy = 0;
  let overpassFails = false;
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const chunk of request) body += chunk;
    const url = new URL(request.url, "http://localhost");
    const send = (value, status = 200) => {
      response.writeHead(status, { "Content-Type": "application/json", "Retry-After": "1" });
      response.end(JSON.stringify(value));
    };
    if (url.pathname === "/search") {
      const q = url.searchParams.get("q");
      send(q === "Nowhere" ? [] : q === "wells" ? [HOTEL, AREA] : q === "Delta State" ? [STATE] : [AREA]);
    } else if (url.pathname === "/interpreter") {
      const query = new URLSearchParams(body).get("data");
      queries.push(query);
      if (overpassFails) {
        send({}, 400);
      } else if (busy > 0) {
        busy -= 1;
        send({}, 502);
      } else {
        send({ elements: [
          { type: "area", id: 3600192787 }, { type: "count", id: 0, tags: { total: "3" } },
          ...(query.includes("area(3600000005)") ? [{ type: "area", id: 3600000005 }, { type: "count", id: 0, tags: { total: "1" } }] : []),
          { type: "count", id: 0, tags: { total: "3" } },
          { type: "node", id: 1, lat: 5.7, lon: 6.5, tags: { name: "Rig 3" } },
          { type: "way", id: 2, center: { lat: 5.5, lon: 6.7 }, tags: {} },
        ] });
      }
    } else if (url.pathname === "/sparql") {
      const query = new URLSearchParams(body).get("query") ?? "";
      queries.push(query);
      const item = (id, rest) => ({ item: { value: `http://www.wikidata.org/entity/${id}` }, ...rest });
      send({ results: { bindings: query.includes('"river delta"')
        ? [item("Q3", { itemLabel: { value: "River Delta" }, location: { value: "Point(6 4.8)" } })]
        : query.includes("EntitySearch")
        ? [item("Q211748", { itemLabel: { value: "oil field" } })]
        : query.includes("wikibase:box")
        ? [item("Q4", { itemLabel: { value: "Inside" }, location: { value: "Point(10 5)" } }),
          item("Q5", { itemLabel: { value: "Outside" }, location: { value: "Point(4 12)" } })]
        : [item("Q1", { itemLabel: { value: "Agbami" }, location: { value: "Point(5.5 3.4)" } }),
          item("Q2", { itemLabel: { value: "Q2" } })] } });
    } else if (url.pathname === "/v1/chat/completions") {
      const chat = JSON.parse(body);
      chats.push(chat);
      const step = script.shift() ?? { content: "Finished" };
      const calls = step.calls?.map(([name, args], index) => ({
        index, id: `call${chats.length}${index}`, function: { name, arguments: typeof args === "string" ? args : JSON.stringify(args) },
      }));
      response.writeHead(200, { "Content-Type": "text/event-stream" });
      response.end(`data: ${JSON.stringify({ choices: [{ delta: { content: step.content, tool_calls: calls }, finish_reason: step.reason }] })}\n\ndata: [DONE]\n\n`);
    } else {
      send(url.pathname === "/v1/models" ? { data: [{ id: "m" }] } : {}, url.pathname.startsWith("/api/") ? 404 : 200);
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const host = `http://127.0.0.1:${server.address().port}`;

  const directory = mkdtempSync(path.join(tmpdir(), "earth-explorer-"));
  mkdirSync(path.join(directory, "config"));
  const file = path.join(directory, "config", "services.yaml");
  writeFileSync(path.join(directory, "config", "models.yaml"), `models:\n  - { name: Test, url: "${host}/v1", model: m }\n`);
  writeFileSync(file, "# Mine\n");
  Object.assign(process.env, {
    EARTH_EXPLORER_HOME: directory,
    EARTH_EXPLORER_OLLAMA_URL: "http://127.0.0.1:1/v1",
    EARTH_EXPLORER_LM_STUDIO_URL: "http://127.0.0.1:1/v1",
    EARTH_EXPLORER_NOMINATIM_URL: `${host}/search`,
    EARTH_EXPLORER_OPEN_METEO_URL: `${host}/meteo`,
    EARTH_EXPLORER_OVERPASS_URL: `${host}/interpreter`,
    EARTH_EXPLORER_PUBCHEM_URL: `${host}/pubchem`,
    EARTH_EXPLORER_OPEN_MATERIALS_DATABASE_URL: `${host}/omdb`,
    EARTH_EXPLORER_MATERIALS_PROJECT_URL: `${host}/mp`,
    EARTH_EXPLORER_OQMD_URL: `${host}/oqmd`,
    EARTH_EXPLORER_WIKIDATA_URL: `${host}/sparql`,
  });
  const root = path.resolve(__dirname, "..", "..");
  let backend = startBackend(root);
  t.after(async () => {
    backend.stop();
    await backend.closed;
    server.closeAllConnections();
    server.close();
    rmSync(directory, { recursive: true });
  });

  async function ask(steps, earlier = []) {
    script = steps;
    const events = [];
    const { messages } = await backend.chat("Test", [...earlier, { role: "user", content: "wells" }], (event) => events.push(event));
    const results = messages.filter(({ role }) => role === "tool").map(({ content }) => JSON.parse(content));
    return { events, messages, results };
  }

  // The model sees what was really found, so that it can correct itself.
  const place = await ask([{ calls: [["show_place", { place: "wells" }]] }, { content: "That is a hotel." }]);
  assert.equal(place.results[0].now_showing.name, HOTEL.display_name);
  assert.equal(place.results[0].now_showing.type, "tourism / hotel");
  assert.equal(place.results[0].other_matches[0].name, "Nigeria");
  assert.deepEqual(place.messages.map(({ role }) => role), ["assistant", "tool", "assistant"]);
  assert.equal(place.messages[0].tool_calls[0].id, place.messages[1].tool_call_id);
  const nigeria = place.results[0].other_matches[0].id;

  // OpenStreetMap has no place with this name, but Wikidata does.
  const delta = await ask([{ calls: [["show_place", { place: "River Delta" }]] }]);
  assert.deepEqual([delta.results[0].now_showing.name, delta.results[0].now_showing.latitude], ["River Delta", 4.8]);

  // Search, wait for a busy server, and show both results together.
  busy = 1;
  const search = await ask([
    { calls: [
      ["find_features", { title: "Oil wells", tags: { man_made: "petroleum_well", 'x"y': "1" }, area: nigeria }],
      ["find_features", { title: "Oil wells", tags: { man_made: 'petroleum"_well' }, area: nigeria }],
      ["search_wikidata", { title: "Oil fields", kind: "oil field", area: "Nigeria" }],
    ] },
  ], place.messages);
  const [invalid, wells, fields] = search.results;
  assert.match(invalid.error, /not valid/);
  assert.equal(wells.found, 3, wells.error);
  assert.deepEqual([wells.loaded, wells.with_name, wells.example_names], [2, 1, ["Rig 3"]]);
  assert.deepEqual([fields.found, fields.with_location, fields.kind_used.id], [2, 1, "Q211748"]);
  assert.match(queries.find((query) => query.includes("foreach")), /area\(3600192787\);.*\["man_made"="petroleum\\"_well"\]/);
  assert.ok(search.events.some(({ status }) => /busy/.test(status ?? "")));

  const state = await ask([{ calls: [["search_wikidata", { title: "Oil fields", kind: "oil field", area: "Delta State" }]] }]);
  assert.deepEqual(state.results[0].example_names, ["Inside"]);
  assert.match(queries.at(-1), /"Point\(3 4\)"[^]*"Point\(14 13\)"/);

  const shown = await ask([{ calls: [["show_markers", { assets: [wells.asset_id, fields.asset_id] }]] }]);
  const { markers } = shown.events.find((event) => event.markers);
  assert.equal(shown.results[0].markers_shown, 3);
  assert.equal(markers.place.display_name, "Nigeria");
  assert.deepEqual(markers.sets.map(({ title, found }) => [title, found]), [["Oil wells in Nigeria", 3], ["Oil fields in Nigeria", 2]]);
  assert.deepEqual(markers.sets[1].items[0], { name: "Agbami", lat: 3.4, lon: 5.5, url: "https://www.wikidata.org/wiki/Q1" });
  assert.equal(markers.sets[1].items[1].name, null);

  // One call searches several areas, and results of the same kind are shown as one set.
  const several = await ask([{ calls: [
    ["find_features", { title: "Oil wells in Nigeria", tags: { man_made: "petroleum_well" }, areas: ["Nigeria", "Delta State", "Nowhere"] }],
  ] }]);
  assert.deepEqual(several.results[0].areas, [{ name: "Nigeria", found: 3 }, { name: "Delta State", found: 1 }]);
  assert.equal(several.results[0].not_searched.length, 1);
  const combined = await ask([{ calls: [["show_markers", { assets: [wells.asset_id, several.results[0].asset_id] }]] }]);
  const [set, ...others] = combined.events.find((event) => event.markers).markers.sets;
  assert.deepEqual([others.length, set.title, set.items.length, set.areas.length], [0, "Oil wells in 2 areas", 2, 2]);

  // The same search uses the saved dataset, whatever it is called. Only a new search adds a version.
  const search1 = { title: "Wells", tags: { man_made: "petroleum_well" }, areas: ["Delta State", "Nigeria"] };
  const before = queries.length;
  const again = await ask([{ calls: [["find_features", search1]] }]);
  assert.equal(queries.length, before);
  assert.equal(again.results[0].asset_id, several.results[0].asset_id);
  assert.match(again.results[0].searched, /just now/);
  const { assets } = await backend.assets();
  const dataset = assets.find(({ id }) => again.results[0].asset_id.startsWith(id.slice(0, 8)));
  assert.equal(dataset.title, "Oil wells in 2 areas");
  assert.match(dataset.license, /ODbL/);
  const columns = Object.fromEntries(dataset.versions[0].columns.map(({ name, type, filled }) => [name, [type, filled]]));
  assert.deepEqual([columns.latitude, columns.name, columns.tags[0]], [["DOUBLE", 2], ["VARCHAR", 1], "MAP(VARCHAR, VARCHAR)"]);

  const refreshed = await ask([{ calls: [["find_features", { ...search1, refresh: true }]] }]);
  assert.equal(queries.length, before + 1);
  assert.equal(refreshed.results[0].asset_id, again.results[0].asset_id.replace("_v1", "_v2"));
  // If a new search fails, the older results are still there.
  overpassFails = true;
  const older = await ask([{ calls: [["find_features", { ...search1, refresh: true }]] }]);
  overpassFails = false;
  assert.deepEqual([older.results[0].asset_id, /older results/.test(older.results[0].note)], [refreshed.results[0].asset_id, true]);

  // Only one backend uses the same data at a time. The second one says why it stops.
  const second = startBackend(root);
  await assert.rejects(second.status(), /Another Earth Explorer uses the data in /);
  await second.closed;

  // Another run of the app finds the same datasets, also the old version.
  const expected = (await backend.assetMarkers([again.results[0].asset_id])).sets;
  backend.stop();
  await backend.closed;
  const other = startBackend(root);
  const saved = await other.assetMarkers([again.results[0].asset_id]).finally(() => other.stop());
  await other.closed;
  backend = startBackend(root);
  assert.deepEqual(saved.sets, expected);
  assert.deepEqual(saved.sets[0].items.map(({ name, lat }) => [name, lat]), [["Rig 3", 5.7], [null, 5.5]]);

  const left = await backend.deleteAsset(dataset.id, 1);
  assert.deepEqual(left.assets.find(({ id }) => id === dataset.id).versions.map(({ number }) => number), [2]);
  await assert.rejects(backend.assetMarkers([again.results[0].asset_id]), /no dataset/);
  await assert.rejects(backend.deleteAsset("../assets", 1), /no longer exists/);
  assert.equal((await backend.deleteAsset(dataset.id, 2)).assets.length, assets.length - 1);
  // Deleted versions are in the trash, with their files. The catalogue knows them; there is no asset.json.
  const trash = path.join(directory, "trash");
  const trashed = readdirSync(trash).sort().map((name) => path.join(trash, name, dataset.id));
  assert.equal(trashed.length, 2);
  assert.ok(existsSync(path.join(trashed[0], "v1", "data.parquet")));
  assert.ok(existsSync(path.join(trashed[1], "v2", "data.parquet")));
  assert.deepEqual(readdirSync(trashed[1]), ["v2"]);
  // Only the version folders move to the trash: the asset folder stays, empty.
  assert.deepEqual(readdirSync(path.join(directory, "assets", dataset.id)), []);

  // A search within a distance of a place, with the distance of each result.
  const around = await ask([{ calls: [
    ["find_features", { title: "Wells near Nigeria", tags: { man_made: "petroleum_well" }, near: "Nigeria", radius_km: 450 }],
  ] }]);
  const nearby = around.results[0];
  assert.equal(around.results[0].error, undefined);
  assert.match(queries.at(-1), /\(around:450000,9\.0,8\.0\)/);
  assert.equal(nearby.within, "450 km around Nigeria");
  assert.deepEqual(nearby.nearest, [{ name: "Rig 3", distance_km: 402.50 }]);
  const { sets: [circled], circles } = await backend.assetMarkers([nearby.asset_id]);
  assert.deepEqual([circled.title, circles[0].radius_km], ["Wells within 450 km of Nigeria", 450]);
  assert.deepEqual(circled.items.map(({ distance_km: away }) => away), [402.50, 414.75]);

  const geo = await ask([{ calls: [
    ["measure_distance", { from: "47.3769, 8.5417", to: ["46.948, 7.4474", "Nigeria", "Nowhere"] }],
    ["draw_circle", { center: "Nigeria", radius_km: "50" }],
    ["draw_circle", { center: "Nigeria", radius_km: 0 }],
  ] }]);
  assert.deepEqual(geo.results[0].distances.map(({ km }) => km && Math.round(km)), [95, 4268, undefined]);
  assert.deepEqual(geo.events.filter(({ circle }) => circle).map(({ circle }) => circle),
    [{ lat: 9, lon: 8, radius_km: 50, label: "50 km around Nigeria", keep: false }]);
  assert.match(geo.results[2].error, /radius_km/);

  // New tables from the chat: typed in, or calculated from other tables.
  const columns1 = [{ name: "name", type: "text" }, { name: "depth", type: "number" }, { name: "opened", type: "date" }];
  const made = await ask([{ calls: [
    ["create_table", { title: "Mine", columns: columns1 }],
    ["create_table", { title: "Mine", columns: columns1, rows: [["Rig 3", 120.5, "2020-01-31"], ["Other", null, null]] }],
    ["create_table", { title: "Mine", columns: columns1, rows: [["Rig 3", "deep", null]] }],
    ["create_table", { title: "Mine", columns: columns1, rows: [["Rig 3"]] }],
  ] }]);
  const [empty, typed, unfit, short] = made.results;
  assert.deepEqual([empty.rows, typed.rows], [0, 2]);
  assert.match(unfit.error, /doesn't fit/);
  assert.match(short.error, /Row 1/);
  const joined = "SELECT t1.name, latitude, longitude, depth, distance_km(latitude, longitude, 9, 8) AS distance_km FROM t1 JOIN t2 USING (name)";
  const derived = await ask([{ calls: [
    ["query_tables", { assets: [nearby.asset_id, typed.asset_id], sql: joined, save_as: "Deep wells" }],
    ["query_tables", { assets: [typed.asset_id], sql: "SELECT count(*) AS n, max(depth) FROM t1" }],
    ["query_tables", { assets: [typed.asset_id], sql: "SELECT * FROM t1 UNION ALL SELECT 'New', 5, NULL", replaces: typed.asset_id }],
    ["query_tables", { assets: [typed.asset_id], sql: "SELECT dept FROM t1" }],
    ["query_tables", { assets: [typed.asset_id], sql: "SELECT * FROM read_text('/etc/hosts')" }],
    ["query_tables", { assets: [typed.asset_id], sql: "DROP TABLE t1" }],
    ["query_tables", { assets: [nearby.asset_id], sql: "SELECT * FROM t1", replaces: nearby.asset_id }],
    ["show_markers", { assets: [typed.asset_id] }],
    ["list_assets", {}],
    ["list_jobs", {}],
    ["list_collections", {}],
    ["list_assets", { collection: "Nowhere" }],
    ["list_jobs", { job: 999 }],
  ] }]);
  const [deep, counted, more, misspelled, outside, drop, search2, nowhere, list, jobs, collections, noCollection, noJob] = derived.results;
  assert.match(nowhere.error, /no locations to show/);
  assert.match(more.saved, /Version 2 of the same table/);
  // No job and no collection yet.
  assert.deepEqual(jobs.jobs, []);
  assert.deepEqual(collections.collections, []);
  assert.match(noCollection.error, /no collection called “Nowhere”/);
  assert.match(noJob.error, /no job #999/);
  assert.deepEqual([deep.rows[0][0], deep.rows[0][3], Math.round(deep.rows[0][4])], ["Rig 3", 120.5, 402]);
  assert.deepEqual([counted.rows, counted.asset_id], [[[2, 120.5]], undefined]);
  assert.deepEqual([more.asset_id, more.found], [typed.asset_id.replace("_v1", "_v2"), 3]);
  assert.match(misspelled.error, /"t1": \["name", "depth", "opened"\]/);
  assert.match(outside.error, /disabled/);
  assert.match(drop.error, /one SELECT/);
  assert.match(search2.error, /can't be replaced/);
  assert.equal(list.tables.find(({ asset_id: id }) => id === deep.asset_id).title, "Deep wells");
  const shownTable = await backend.assetMarkers([deep.asset_id]);
  assert.deepEqual([shownTable.sets[0].title, shownTable.sets[0].items.length, shownTable.sets[0].source], ["Deep wells", 1, null]);
  const saved1 = (await backend.assets()).assets.find(({ title }) => title === "Deep wells");
  assert.match(saved1.license, /ODbL/);
  assert.deepEqual(saved1.versions[0].recipe.inputs.map(({ title }) => title), ["Wells within 450 km of Nigeria", "Mine"]);

  // The app reads tables in pages, and can sort them.
  const rows = (options) => backend.assetRows({ asset: more.asset_id, offset: 0, limit: 10, ...options });
  const page = await rows({});
  assert.deepEqual([page.total, page.rows[0]], [3, ["Rig 3", 120.5, "2020-01-31"]]);
  assert.deepEqual((await rows({ sort: "depth", limit: 2 })).rows.map(([name]) => name), ["New", "Rig 3"]);
  assert.deepEqual((await rows({ sort: "depth", descending: true, offset: 2 })).rows.map(([name]) => name), ["Other"]);
  assert.equal((await rows({ sort: 'x" DESC; DROP' })).rows.length, 3);
  await assert.rejects(rows({ limit: 100_000 }), /does not exist/);

  // Tables that people make: choices, coordinates and links, changed in the chat or the app.
  const propertyColumns = [
    { name: "name", type: "text" }, { name: "coordinate", type: "coordinate" }, { name: "price", type: "number" },
    { name: "type", type: "choice", options: ["apartment", "house", "ground"] }, { name: "url", type: "url" },
  ];
  const propertySteps = await ask([{ calls: [
    ["create_table", { title: "Properties", columns: propertyColumns, rows: [["Casa Rossa", "46.54, 10.13", "1'250'000", "House", "https://example.com/1"]] }],
    ["create_table", { title: "Bad", columns: propertyColumns, rows: [["Castle", null, null, "castle", null]] }],
    ["create_table", { title: "Bad", columns: [{ name: "type", type: "choice" }] }],
  ] }]);
  const [properties, badChoice, noOptions] = propertySteps.results;
  assert.equal(properties.rows, 1);
  assert.match(badChoice.error, /one of: apartment, house, ground/);
  assert.match(noOptions.error, /needs options/);
  const edits = await ask([{ calls: [
    ["edit_table", { asset: properties.asset_id, add_rows: [{ name: "Plot", type: "ground", coordinate: [46.5, 10.1] }],
      update: [{ where: "name = 'Casa Rossa'", set: { price: 1_100_000 } }], add_columns: [{ name: "surface", type: "number" }] }],
    ["edit_table", { asset: properties.asset_id.replace("_v1", "_v2"), delete_where: "type = 'ground'", rename_columns: { surface: "surface_m2" } }],
    ["edit_table", { asset: properties.asset_id.replace("_v1", "_v3"), update: [{ where: "true", set: { type: "castle" } }] }],
    ["edit_table", { asset: properties.asset_id, add_rows: [{ name: "Old" }] }],
    ["edit_table", { asset: nearby.asset_id, delete_where: "true" }],
  ] }]);
  const [grown, shrunk, refused, old, searched] = edits.results;
  assert.deepEqual([grown.rows, grown.added, grown.changed, grown.columns.at(-1)], [2, 1, 1, "surface"]);
  assert.deepEqual([shrunk.rows, shrunk.deleted, shrunk.columns.at(-1)], [1, 1, "surface_m2"]);
  assert.match(refused.error, /castle.*Nothing was changed/);
  assert.match(old.error, /latest version/);
  assert.match(searched.error, /can't be changed/);
  const propertyRows = await backend.assetRows({ asset: shrunk.asset_id, offset: 0, limit: 10 });
  assert.deepEqual(propertyRows.rows, [["Casa Rossa", { latitude: 46.54, longitude: 10.13 }, 1_100_000, "house", "https://example.com/1", null]]);
  assert.deepEqual(propertyRows.columns.map(({ kind }) => kind), ["text", "coordinate", "number", "choice", "url", "number"]);
  const onMap = await backend.assetMarkers([shrunk.asset_id]);
  assert.deepEqual(onMap.sets[0].items, [{ name: "Casa Rossa", lat: 46.54, lon: 10.13, url: "https://example.com/1" }]);
  // The app makes a table, saves the whole table at once, and copies search results.
  const made2 = await backend.createAsset("Visits", [{ name: "site", kind: "text" }]);
  // A link opens a table without the list; the list comes in pages.
  const linked = await backend.byReference(made2.reference, "structured");
  assert.deepEqual([linked.asset.title, linked.version.reference, linked.asset.sessions], ["Visits", made2.reference, []]);
  await assert.rejects(backend.byReference(made2.reference, "unstructured"), /document is no longer here/);
  const firstPage = await backend.assets();
  assert.deepEqual([firstPage.total, firstPage.has_more, firstPage.assets[0].title], [firstPage.assets.length, false, "Visits"]);
  await assert.rejects(backend.assets("nonsense"), /out of date/);
  const appColumns = [{ name: "site", kind: "text" }, { name: "when", kind: "date" }];
  const saved2 = await backend.editAsset(made2.reference, appColumns, [["Rig 3", "2026-12-18"], ["Rig 4", ""]]);
  assert.deepEqual((await backend.assetRows({ asset: saved2.reference, offset: 0, limit: 10 })).rows, [["Rig 3", "2026-12-18"], ["Rig 4", null]]);
  await assert.rejects(backend.editAsset(saved2.reference, appColumns, [["Rig 5", "18.12.2026"]]), /Row 1: “18.12.2026” doesn't fit when/);
  await assert.rejects(backend.editAsset(made2.reference, appColumns, []), /latest version/);
  await assert.rejects(backend.editAsset(nearby.asset_id, appColumns, []), /can't be changed/);
  await assert.rejects(backend.createAsset("", appColumns), /name/);
  const copied = await backend.copyAsset(nearby.asset_id);
  const copiedTable = (await backend.assets()).assets.find(({ versions }) => versions[0].reference === copied.reference);
  assert.deepEqual([copiedTable.title, copiedTable.versions[0].rows], ["Wells within 450 km of Nigeria (copy)", 2]);

  // Charts: the backend counts, the app draws, and the model gets the numbers.
  const charted = await ask([{ calls: [
    ["make_chart", { asset: nearby.asset_id, type: "histogram", x: "distance_km", bins: 2 }],
    ["make_chart", { asset: more.asset_id, type: "bar", x: "name", y: "depth", aggregate: "sum", limit: 1 }],
    ["make_chart", { asset: more.asset_id, type: "line", x: "opened" }],
    ["make_chart", { asset: more.asset_id, type: "scatter", x: "depth", y: "depth", where: "name <> 'New'" }],
    ["make_chart", { asset: more.asset_id, type: "histogram", x: "name" }],
    ["make_chart", { asset: more.asset_id, type: "bar", x: "name", where: "name IN (SELECT * FROM read_text('/etc/hosts'))" }],
    ["make_chart", { asset: more.asset_id, type: "pie", x: "name" }],
  ] }]);
  const [spread, summed, dated, paired, notNumbers, sneaky, pie] = charted.results;
  assert.deepEqual([spread.min, spread.max, spread.bins.map(([, , n]) => n).reduce((a, b) => a + b)], [402.5, 414.75, 2]);
  assert.deepEqual([summed.shown, summed.other], [[["Rig 3", 120.5]], { groups: 2, value: 5 }]);
  assert.deepEqual([dated.points, dated.first, dated.with_a_value], [1, ["2020-01-31", 1], 1]);
  assert.deepEqual([paired.rows, paired.with_both_numbers], [2, 1]);
  assert.match(notNumbers.error, /no numbers/);
  assert.match(sneaky.error, /disabled/);
  assert.match(pie.error, /histogram, bar, line, scatter/);
  const charts = charted.events.filter(({ chart }) => chart).map(({ chart }) => chart);
  assert.equal(charts.length, 4);
  assert.deepEqual([charts[0].mappable, charts[1].mappable, charts[0].asset], [true, false, nearby.asset_id]);
  assert.match(charted.messages.find(({ role }) => role === "tool").content, /describe what it shows/i);
  // A column of the chart shows its rows on the globe.
  const bin = { column: "distance_km", from: charts[0].bins[0].from, to: charts[0].bins[0].to };
  const picked = await backend.assetMarkers([nearby.asset_id], bin);
  assert.deepEqual([picked.sets[0].items.map(({ name }) => name), picked.selection], [["Rig 3"], bin]);
  assert.match(picked.sets[0].title, /distance_km 400 to 410/);
  const named = await backend.assetMarkers([deep.asset_id], { column: "name", value: "Rig 3", where: "depth > 100" });
  assert.equal(named.sets[0].found, 1);
  await assert.rejects(backend.assetMarkers([deep.asset_id], { column: "name", value: "x", where: "1=1; DROP TABLE t1" }), /one SELECT/);

  // The session log has every step in order, with what was sent and received.
  const log = createSessionLog(backend, { id: randomUUID() });
  const recorder = createSessionRecorder(log);
  async function recordedTypes(steps) {
    script = steps;
    const before = log.file ? (await backend.readSession(log.file)).length : 1;
    const answer = recorder.startAnswer("Test");
    await backend.chat("Test", [{ role: "user", content: "wells" }], answer.add, answer.trace);
    answer.finish("complete");
    await log.settled();
    const entries = await backend.readSession(log.file);
    return entries.slice(before);
  }
  busy = 1;
  const tags = { man_made: "petroleum_well" };
  const steps = await recordedTypes([
    { content: "<think>Where?</think>Searching.", calls: [["find_features", { title: "Wells", tags, areas: ["Delta State"] }]] },
    { content: "Done searching." },
  ]);
  assert.deepEqual(steps.map(({ type }) => type), [
    "screen", "system", "model_request", "thinking", "answer", "model_response",
    "tool_call", "api_cached", "api_request", "api_response", "api_request", "api_response", "asset", "tool_result",
    "model_request", "answer", "model_response", "finished",
  ]);
  const first = (type) => steps.find((entry) => entry.type === type);
  // Nothing was sent about the screen: the log says so, and the prompt has no note.
  assert.deepEqual(Object.keys(first("screen")).sort(), ["outcome", "time", "type"]);
  assert.equal(first("screen").outcome, "absent");
  assert.match(first("system").prompt, /Earth Explorer/);
  const offered = first("system").tools.map((tool) => tool.function.name);
  assert.ok(["clear_map", "query_tables", "read_document", "search_web", "show_view"].every((name) => offered.includes(name)));
  assert.deepEqual([first("thinking").text, first("answer").text], ["Where?", "Searching."]);
  assert.deepEqual(first("tool_call").arguments, { title: "Wells", tags, areas: ["Delta State"] });
  assert.match(first("api_request").parameters.data, /petroleum_well/);
  const responses = steps.filter(({ type }) => type === "api_response");
  assert.deepEqual(responses.map(({ status }) => status), [502, 200]);
  assert.equal(responses[1].body.elements.find(({ type }) => type === "node").tags.name, "Rig 3");
  assert.equal(first("tool_result").output.source, "OpenStreetMap");
  const sent = await backend.sessionData(log.file, first("model_request").data);
  assert.deepEqual(sent.messages.map(({ role }) => role), ["system", "user"]);
  // The catalogue knows which session used the table, from the log.
  const used = (await backend.assets()).assets.find(({ id }) => id === first("asset").id);
  assert.deepEqual(used.sessions.map(({ file, versions }) => [file, versions]), [[log.file, [first("asset").version]]]);
  // The prompt is only repeated when it changes. The screen is logged with each question.
  assert.deepEqual((await recordedTypes([])).slice(0, 2).map(({ type }) => type), ["screen", "model_request"]);
  // An answer that is stopped is saved as far as it came, before what stopped it.
  const stopped = recorder.startAnswer("Test");
  stopped.add({ tool: { id: "a", name: "clear_map", title: "Clear map", details: "", arguments: "{}" } });
  stopped.add({ text: "Once upon" });
  stopped.flush();
  log.write({ type: "user", text: "/home" });
  stopped.finish("stopped");
  stopped.add({ text: "too late" });
  await log.settled();
  const ending = (await backend.readSession(log.file)).slice(-4);
  assert.deepEqual(ending.map(({ type, text, summary, status }) => [type, text ?? summary ?? status]), [
    ["answer", "Once upon"], ["user", "/home"], ["tool_result", "Stopped"], ["finished", "stopped"],
  ]);

  // Mistakes are reported to the model, and don't end the conversation. The server says that the calls are complete:
  // without that, arguments that can't be read are a reply that broke off.
  const wrong = await ask([{ reason: "tool_calls", calls: [
    ["nope", {}], ["show_place", "{broken"], ["show_place", { place: "Nowhere" }], ["show_markers", { assets: ["results99"] }],
  ] }]);
  assert.deepEqual(wrong.results.map(({ error }) => typeof error), Array(4).fill("string"));
  assert.equal(wrong.messages.at(-1).content, "Finished");

  // A model that never stops searching stops at tool_steps, and says so: the chat offers Continue.
  const modelsFile = path.join(directory, "config", "models.yaml");
  const models = readFileSync(modelsFile, "utf8");
  writeFileSync(modelsFile, `tool_steps: 10\n${models}`);
  chats.length = 0;
  const endless = await ask(Array.from({ length: 20 }, () => ({ content: "", calls: [["clear_map", {}]] })));
  assert.equal(chats.length, 10);
  assert.equal(chats.at(-1).tool_choice, "none");
  assert.deepEqual([endless.messages.at(-1).role, endless.messages.at(-1).tool_calls], ["assistant", undefined]);
  assert.match(endless.messages.at(-1).content, /^I stopped after 10 steps with tools, before I was done\. Click Continue/);
  assert.deepEqual(endless.events.filter((event) => event.stopped), [{ stopped: { steps: 10 } }]);
  writeFileSync(modelsFile, models);

  // Switches decide which tools a model gets: General gets each one that can be used, but for
  // what the two mappers and the materials expert do, which it asks instead.
  const all = (await backend.tools()).tools.filter(({ name, reason }) => !reason && !["locate_map", "read_chart", "check_molecule", "save_materials"].includes(name)).map(({ name }) => name).concat("ask_agent");
  const names = async () => {
    await ask([]);
    return (chats.at(-1).tools ?? []).map((tool) => tool.function.name);
  };
  assert.deepEqual(new Set(await names()), new Set(all));
  assert.ok(all.includes("show_view"));
  const { services } = await backend.saveService("overpass", { enabled: false });
  assert.equal(services.find(({ id }) => id === "overpass").status, "Off");
  assert.ok(!(await names()).includes("find_features"));
  const { tools } = await backend.saveTool("clear_map", false);
  assert.deepEqual(tools.find(({ name }) => name === "find_features").missing, ["Overpass"]);
  assert.ok(!(await names()).includes("clear_map"));
  await backend.saveService("overpass", { enabled: true });
  await backend.saveTool("clear_map", true);
  assert.deepEqual(new Set(await names()), new Set(all));
  assert.match(readFileSync(file, "utf8"), /^# Mine/);

  await assert.rejects(backend.saveService("overpass", { url: "nope" }), /starts with http/);
  await assert.rejects(backend.saveService("map_tiles", { enabled: false }), /can't be changed/);
  const moved = await backend.saveService("overpass", { url: `${host}/gone` });
  assert.deepEqual(moved.services.filter(({ custom }) => custom).map(({ url }) => url), [`${host}/gone`]);
  await backend.saveService("overpass", { url: "" });
  await backend.saveService("nominatim", { enabled: false });
  await backend.saveService("open_meteo", { enabled: false });
  await assert.rejects(backend.geocode("Nigeria"), /turned off/);
  writeFileSync(file, "services: [1]");
  await assert.rejects(backend.services(), /needs settings/);
});
