const assert = require("node:assert/strict");
const { test } = require("node:test");
const { circlePositions, mainPositions, pointRange } = require("../../src/frontend/renderer/framing");

const box = (west, south, east, north) =>
  [[[west, south], [east, south], [east, north], [west, north], [west, south]]];
const multi = (...coordinates) => ({ type: "MultiPolygon", coordinates });

const mainland = box(-5, 42, 8, 51);
const nearbyIsland = box(8.5, 41, 9.5, 43);
const overseas = box(-54, 2, -51, 6);

test("distant territories are left out and nearby islands are kept", () => {
  const positions = mainPositions(multi(overseas, nearbyIsland, mainland), [2, 46]);
  assert.equal(positions.length, 10);
  assert.equal(Math.min(...positions.map(([lon]) => lon)), -5);
  assert.equal(Math.max(...positions.map(([lon]) => lon)), 9.5);
});

test("the largest part is used when no part contains the point", () => {
  assert.deepEqual(mainPositions(multi(overseas, mainland), [100, 0]), mainland[0]);
});

test("parts on both sides of the date line stay together", () => {
  const positions = mainPositions(multi(box(176, -20, 180, -15), box(-180, -20, -178, -15)), [179, -18]);
  assert.equal(positions.length, 10);
});

test("shapes with a single part are framed whole", () => {
  assert.equal(mainPositions({ type: "Polygon", coordinates: mainland }, [2, 46]), null);
  assert.equal(mainPositions(multi(mainland), [2, 46]), null);
  assert.equal(mainPositions({ type: "LineString", coordinates: [[0, 0], [1, 1]] }, [0, 0]), null);
});

test("large places without a shape are shown from farther away", () => {
  assert.ok(pointRange("desert") > pointRange("city"));
  assert.equal(pointRange("restaurant"), pointRange(null));
  assert.equal(pointRange("constructor"), pointRange(undefined));
});

test("a circle has the same distance everywhere, also across the date line", () => {
  for (const center of [{ lat: 46.5, lon: 10.1 }, { lat: -17, lon: 179.9 }]) {
    const positions = circlePositions({ ...center, radius_km: 50 }, 36);
    assert.equal(positions.length, 37);
    for (const [lon, lat] of positions) {
      const toRadians = Math.PI / 180;
      const cosine = Math.sin(lat * toRadians) * Math.sin(center.lat * toRadians)
        + Math.cos(lat * toRadians) * Math.cos(center.lat * toRadians) * Math.cos((lon - center.lon) * toRadians);
      assert.ok(Math.abs(Math.acos(cosine) * 6371.0088 - 50) < 0.01);
      assert.ok(Math.abs(lon) <= 180);
    }
  }
});
