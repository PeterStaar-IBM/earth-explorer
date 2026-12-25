const assert = require("node:assert/strict");
const { test } = require("node:test");
const { countHexagons, countSteps, hexagonAt, hexagonOutline } = require("../../src/frontend/renderer/hexagons");

test("every point is counted once, in the hexagon around it", () => {
  const points = Array.from({ length: 500 }, (_, index) => ({ lon: -104 + (index % 25) / 7, lat: 31 + Math.floor(index / 25) / 9 }));
  const cells = [...countHexagons([points, points.slice(0, 10)], 0.25).values()];
  assert.equal(cells.reduce((sum, { total }) => sum + total, 0), 510);
  assert.equal(cells.reduce((sum, { counts }) => sum + counts[1], 0), 10);
  for (const { position } of cells) {
    const [[lon, lat], ...corners] = hexagonOutline(position, 0.25);
    assert.equal(corners.length, 6);
    assert.deepEqual(hexagonAt(lon, lat, 0.25), position);
  }
});

test("color steps start at one and cover the highest count", () => {
  assert.deepEqual(countSteps(1), [1]);
  for (const max of [2, 7, 100, 14_391]) {
    const steps = countSteps(max);
    assert.equal(steps[0], 1);
    assert.ok(steps.length <= 5 && steps.at(-1) <= max);
    assert.deepEqual(steps, [...new Set(steps)].sort((a, b) => a - b));
  }
});
