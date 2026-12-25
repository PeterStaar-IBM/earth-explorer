const assert = require("node:assert/strict");
const { test } = require("node:test");
const { allPositions } = require("../../src/frontend/renderer/framing");
const { MAX_LEVEL, flatness, settledLevel, sharpScreenSpaceError, tileLevel, tileResolution } = require("../../src/frontend/renderer/map-view");

test("the globe becomes flat between 15 and 5 km", () => {
  assert.deepEqual([flatness(1e6), flatness(15_000), flatness(10_000), flatness(5_000), flatness(100)], [0, 0, 0.5, 1, 1]);
});

test("zooming stops where the map tiles are sharp", () => {
  assert.equal(tileLevel(tileResolution(17, 0.8), 0.8), 17);
  // A small zoom moves one step in its direction, and a large one stops at the nearest step.
  assert.deepEqual([settledLevel(16, 16.2), settledLevel(16, 15.8), settledLevel(12, 15.8), settledLevel(16, 16)], [17, 15, 16, 16]);
  assert.equal(settledLevel(18.9, 21), MAX_LEVEL);
});

test("tiles are never stretched or shrunk by more than half a level", () => {
  for (let degrees = 0; degrees <= 80; degrees += 5) {
    const latitude = (degrees * Math.PI) / 180;
    const limit = sharpScreenSpaceError(latitude);
    for (const pixel of [0.3, 1, 7, 100]) {
      // Like Cesium: use the first globe level whose error is within the limit, and the nearest tile level for it.
      let spacing = tileResolution(0, 0) / 2;
      while (spacing / pixel > limit) {
        spacing /= 2;
      }
      const tile = tileResolution(Math.round(tileLevel(spacing, latitude)), latitude);
      assert.ok(Math.abs(Math.log2(tile / pixel)) <= 0.501, `${degrees}° at ${pixel} m`);
    }
  }
});

test("all positions of a shape are found", () => {
  assert.deepEqual(allPositions({ type: "Point", coordinates: [1, 2] }), [[1, 2]]);
  assert.deepEqual(allPositions({ type: "GeometryCollection", geometries: [
    { type: "LineString", coordinates: [[1, 2], [3, 4]] }, { type: "Polygon", coordinates: [[[5, 6], [7, 8]]] },
  ] }), [[1, 2], [3, 4], [5, 6], [7, 8]]);
});
