const assert = require("node:assert/strict");
const { once } = require("node:events");
const { existsSync, mkdtempSync, readFileSync, rmSync, statSync } = require("node:fs");
const { createServer } = require("node:http");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { startBackend } = require("../../src/frontend/main/backend-process");

test("the desktop backend becomes ready and handles geocoding", { timeout: 30_000 }, async (t) => {
  const shape = {
    type: "Polygon",
    coordinates: [[[1, 45], [2, 45], [2, 46], [1, 45]]],
  };
  const nominatimRequests = [];
  const providers = createServer((request, response) => {
    const url = new URL(request.url, "http://localhost");
    response.setHeader("Content-Type", "application/json");
    if (url.pathname === "/open-meteo") {
      response.end(JSON.stringify({ results: [{ latitude: 46, longitude: 2, name: "Fallback" }] }));
      return;
    }

    const q = url.searchParams.get("q");
    nominatimRequests.push({ q, at: performance.now() });
    if (q === "Fallback") {
      response.end("invalid JSON");
      return;
    }

    if (q === "the Desert" || q === "Desert" || q === "The Town") {
      const [lat, importance] = q === "Desert" ? ["22", 0.66] : ["33", q === "The Town" ? 0.7 : 0.05];
      response.end(JSON.stringify([{ lat, lon: "9", display_name: q, type: "desert", importance }]));
      return;
    }

    const geojson = q === "Region" ? shape : { type: "Point", coordinates: [2, 46] };
    response.end(JSON.stringify([{ lat: "46", lon: "2", display_name: q, geojson }]));
  });
  providers.listen(0, "127.0.0.1");
  await once(providers, "listening");
  const providerUrl = `http://127.0.0.1:${providers.address().port}`;
  process.env.EARTH_EXPLORER_NOMINATIM_URL = `${providerUrl}/nominatim`;
  process.env.EARTH_EXPLORER_OPEN_METEO_URL = `${providerUrl}/open-meteo`;
  const assets = mkdtempSync(path.join(tmpdir(), "earth-explorer-"));
  // A home that does not exist yet: the backend makes it, private to you.
  const home = path.join(assets, "home");
  process.env.EARTH_EXPLORER_HOME = home;
  const backend = startBackend(path.resolve(__dirname, "..", ".."));
  t.after(async () => {
    backend.stop();
    await backend.closed;
    providers.closeAllConnections();
    providers.close();
    rmSync(assets, { recursive: true });
  });

  await backend.status();
  for (const folder of ["", "config", "db", "assets", "sessions", "staging", "trash"]) {
    assert.equal(statSync(path.join(home, folder)).mode & 0o777, 0o700, `${folder || "home"} is private`);
  }
  assert.equal(statSync(path.join(home, "app.lock")).mode & 0o777, 0o600);
  const [point, region] = await Promise.all([backend.geocode("Town"), backend.geocode("Region")]);
  assert.equal(point.kind, "point");
  assert.equal(point.geometry, null);
  assert.equal(region.kind, "shape");
  assert.deepEqual(region.geometry, shape);

  assert.deepEqual(await backend.geocode("town"), point);
  assert.equal(nominatimRequests.filter(({ q }) => q === "Town").length, 1);
  assert.equal(nominatimRequests.length, 2);
  assert.ok(nominatimRequests[1].at - nominatimRequests[0].at >= 950);
  // Places are kept in the cache database of the home.
  assert.ok(existsSync(path.join(home, "db", "cache.sqlite")));

  const trace = [];
  const fallback = await backend.geocode("Fallback", (entry) => trace.push(entry));
  assert.deepEqual(trace.map(({ type, service, status }) => [type, service, status]), [
    ["api_request", "Nominatim", undefined], ["api_response", "Nominatim", 200],
    ["api_request", "Open-Meteo", undefined], ["api_response", "Open-Meteo", 200],
  ]);
  assert.equal(trace[1].body, "invalid JSON");
  assert.equal(fallback.kind, "point");
  assert.equal(fallback.display_name, "Fallback");
  const desert = await backend.geocode("the Desert");
  assert.equal(desert.display_name, "Desert");
  assert.equal(desert.feature_type, "desert");
  nominatimRequests.length = 0;
  assert.equal((await backend.geocode("The Town")).display_name, "The Town");
  assert.deepEqual(nominatimRequests.map(({ q }) => q), ["The Town"]);
  await assert.rejects(backend.geocode(" "), /Enter a place name/);

  // A backend that crashes: the app says that it stopped, not "fetch failed".
  process.kill(Number(readFileSync(path.join(home, "app.lock"), "utf8")), "SIGKILL");
  await assert.rejects(backend.assets(), /The Earth Explorer backend stopped\. Quit Earth Explorer and start it again\./);
  await backend.closed;
});
