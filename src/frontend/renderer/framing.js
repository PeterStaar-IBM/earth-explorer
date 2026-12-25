// Chooses what the camera should frame for a place.

// Parts are framed together when the gap between them is at most this share of
// the main part's size. This keeps nearby islands and drops distant territories.
const NEARBY_GAP = 0.25;

// Camera distance in meters for places that have a point but no shape.
const DEFAULT_POINT_RANGE = 9_000;
const POINT_RANGES = {
  ocean: 12_000_000,
  continent: 8_000_000,
  desert: 4_000_000,
  sea: 2_000_000,
  country: 2_000_000,
  reef: 1_500_000,
  mountain_range: 1_000_000,
  archipelago: 800_000,
  state: 600_000,
  region: 600_000,
  province: 400_000,
  bay: 200_000,
  strait: 200_000,
  county: 100_000,
  island: 100_000,
  city: 40_000,
  peak: 25_000,
  volcano: 25_000,
  town: 15_000,
};

function pointRange(type) {
  return Object.hasOwn(POINT_RANGES, type ?? "") ? POINT_RANGES[type] : DEFAULT_POINT_RANGE;
}

function contains(ring, [x, y]) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) {
      inside = !inside;
    }
  }
  return inside;
}

function describe(ring) {
  let twiceArea = 0;
  const box = { west: Infinity, east: -Infinity, south: Infinity, north: -Infinity };
  ring.forEach(([x, y], index) => {
    const [nextX, nextY] = ring[(index + 1) % ring.length];
    twiceArea += x * nextY - nextX * y;
    box.west = Math.min(box.west, x);
    box.east = Math.max(box.east, x);
    box.south = Math.min(box.south, y);
    box.north = Math.max(box.north, y);
  });
  // Degrees of longitude shrink toward the poles.
  const scale = Math.cos((((box.south + box.north) / 2) * Math.PI) / 180);
  return { ring, box, area: (Math.abs(twiceArea) / 2) * scale };
}

function longitudeGap(a, b) {
  // The shifts handle places that cross the date line.
  return Math.min(...[-360, 0, 360].map((shift) =>
    Math.max(0, b.west + shift - a.east, a.west - b.east - shift)));
}

function gapBetween(a, b) {
  const latitudeGap = Math.max(0, b.south - a.north, a.south - b.north);
  const middle = (Math.max(a.south, b.south) + Math.min(a.north, b.north)) / 2;
  return Math.hypot(longitudeGap(a, b) * Math.cos((middle * Math.PI) / 180), latitudeGap);
}

// Returns the [longitude, latitude] positions to frame: the main part of a
// multi-part place without its distant territories, or null to frame everything.
function mainPositions(geometry, point) {
  if (geometry?.type !== "MultiPolygon" || geometry.coordinates.length < 2) {
    return null;
  }

  const parts = geometry.coordinates.map(([outer]) => describe(outer));
  const main = parts.find(({ ring }) => contains(ring, point))
    ?? parts.reduce((largest, part) => (part.area > largest.area ? part : largest));
  const { west, east, south, north } = main.box;
  const size = Math.hypot((east - west) * Math.cos((((south + north) / 2) * Math.PI) / 180), north - south);

  // The list grows while it is being walked, so chains of islands are followed.
  const framed = [main];
  const others = new Set(parts.filter((part) => part !== main));
  for (const { box } of framed) {
    for (const part of others) {
      if (gapBetween(box, part.box) <= size * NEARBY_GAP) {
        others.delete(part);
        framed.push(part);
      }
    }
  }
  return framed.flatMap(({ ring }) => ring);
}

// Returns every [longitude, latitude] position of a shape.
function allPositions({ geometries, coordinates }) {
  if (geometries) {
    return geometries.flatMap(allPositions);
  }
  return typeof coordinates[0] === "number" ? [coordinates] : coordinates.flatMap((part) => allPositions({ coordinates: part }));
}

// The [longitude, latitude] positions of a circle on the ground. The first one is the northernmost.
function circlePositions({ lat, lon, radius_km: radius }, count = 180) {
  const toRadians = Math.PI / 180;
  const angle = radius / 6371.0088;
  const start = lat * toRadians;
  return Array.from({ length: count + 1 }, (_, index) => {
    const bearing = (index / count) * 2 * Math.PI;
    const end = Math.asin(Math.sin(start) * Math.cos(angle) + Math.cos(start) * Math.sin(angle) * Math.cos(bearing));
    const turn = Math.atan2(
      Math.sin(bearing) * Math.sin(angle) * Math.cos(start), Math.cos(angle) - Math.sin(start) * Math.sin(end)
    );
    return [((lon + turn / toRadians + 540) % 360) - 180, end / toRadians];
  });
}

if (typeof module !== "undefined") {
  module.exports = { allPositions, circlePositions, mainPositions, pointRange };
}
