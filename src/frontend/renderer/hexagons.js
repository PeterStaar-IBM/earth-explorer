// Groups many points into hexagons, so that the map shows how dense they are.
const SIZE_STEPS = 5;

// Web Mercator, in degrees. Hexagons keep their shape in it at every latitude.
function toMercator(lat) {
  const limited = Math.max(-85, Math.min(85, lat));
  return (Math.log(Math.tan(Math.PI / 4 + (limited * Math.PI) / 360)) * 180) / Math.PI;
}

function fromMercator(y) {
  return (Math.atan(Math.exp((y * Math.PI) / 180)) * 360) / Math.PI - 90;
}

// The column and row of the hexagon around a point. The radius is in degrees.
function hexagonAt(lon, lat, radius) {
  const r = ((2 / 3) * toMercator(lat)) / radius;
  const q = ((Math.sqrt(3) / 3) * lon) / radius - r / 2;
  let column = Math.round(q);
  let row = Math.round(r);
  const third = Math.round(-q - r);
  const [dq, dr, ds] = [Math.abs(column - q), Math.abs(row - r), Math.abs(third + q + r)];
  if (dq > dr && dq > ds) {
    column = -row - third;
  } else if (dr > ds) {
    row = -column - third;
  }
  return [column, row];
}

// The [longitude, latitude] of the center, followed by the six corners.
function hexagonOutline([column, row], radius, scale = 1) {
  const x = radius * Math.sqrt(3) * (column + row / 2);
  const y = radius * 1.5 * row;
  const corners = Array.from({ length: 6 }, (_, index) => {
    const angle = ((60 * index - 30) * Math.PI) / 180;
    return [x + radius * scale * Math.cos(angle), fromMercator(y + radius * scale * Math.sin(angle))];
  });
  return [[x, fromMercator(y)], ...corners];
}

// Counts the points of each set in every hexagon. Each set is a list of { lon, lat }.
function countHexagons(sets, radius) {
  const cells = new Map();
  sets.forEach((points, index) => {
    for (const { lon, lat } of points) {
      const position = hexagonAt(lon, lat, radius);
      const key = position.join();
      let cell = cells.get(key);
      if (!cell) {
        cell = { position, total: 0, counts: sets.map(() => 0) };
        cells.set(key, cell);
      }
      cell.total += 1;
      cell.counts[index] += 1;
    }
  });
  return cells;
}

// The lowest count of each color step. Steps grow by a constant factor,
// because a few places often have far more points than the rest.
function countSteps(max) {
  const starts = Array.from({ length: SIZE_STEPS }, (_, step) => Math.round((max + 1) ** (step / SIZE_STEPS)));
  return [...new Set(starts)].filter((start) => start <= max);
}

if (typeof module !== "undefined") {
  module.exports = { hexagonAt, hexagonOutline, countHexagons, countSteps };
}
