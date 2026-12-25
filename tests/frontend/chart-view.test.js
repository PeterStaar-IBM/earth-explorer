const assert = require("node:assert/strict");
const { test } = require("node:test");
const { chartCaption, formatValue, timeTicks, valueTicks } = require("../../src/frontend/renderer/chart-view");

test("chart numbers are short and readable", () => {
  assert.deepEqual([0, 3, 2.345678, 0.012345, 120.5, 9_999, 51_161, 2_400_000, null].map(formatValue),
    ["0", "3", "2.35", "0.0123", "121", "9,999", "51.2K", "2.4M", "no value"]);
  assert.equal(formatValue("clinic"), "clinic");
});

test("axes have round ticks", () => {
  assert.deepEqual(valueTicks(0, 37, 4), [0, 10, 20, 30, 40].filter((tick) => tick <= 37));
  assert.deepEqual(valueTicks(0.1, 0.35, 4), [0.1, 0.2, 0.3]);
  assert.deepEqual(valueTicks(5, 5, 4), [5, 5.25, 5.5, 5.75, 6]);
  const years = timeTicks(Date.UTC(1950, 3, 2), Date.UTC(2020, 6, 1), 4);
  assert.equal(years.unit, "year");
  assert.deepEqual(years.ticks.map((time) => new Date(time).getUTCFullYear()), [1960, 1980, 2000, 2020]);
  const months = timeTicks(Date.UTC(2024, 0, 15), Date.UTC(2024, 11, 1), 4);
  assert.equal(months.unit, "month");
  assert.deepEqual(months.ticks.map((time) => new Date(time).getUTCMonth()), [3, 6, 9]);
  assert.equal(timeTicks(Date.UTC(2024, 0, 1), Date.UTC(2024, 0, 20), 4).unit, "day");
});

test("the caption says how many rows have no value", () => {
  const histogram = { type: "histogram", rows: 500, used: 142, x: { name: "beds" }, y: { name: null } };
  assert.equal(chartCaption(histogram), "142 of 500 rows have a value in beds");
  assert.equal(chartCaption({ ...histogram, used: 500, where: "distance_km < 20" }), "All 500 rows where distance_km < 20");
  const bar = { type: "bar", rows: 3, used: 2, x: { name: "name" }, y: { name: "depth", aggregate: "sum" }, other: { groups: 1, value: null } };
  assert.equal(chartCaption(bar), "2 of 3 rows have a number in depth · 1 more group not shown");
  const scatter = { type: "scatter", rows: 51_161, used: 4_000, points: Array(1000), correlation: -0.0749, x: {}, y: {} };
  assert.equal(chartCaption(scatter), "4,000 of 51,161 rows have both values · 1,000 of them drawn, chosen at random · correlation -0.07");
  const line = { type: "line", rows: 9, used: 9, step: "month", x: { name: "opened", time: true }, y: {} };
  assert.equal(chartCaption(line), "All 9 rows · per month");
});
