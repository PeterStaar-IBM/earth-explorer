// Close to the ground, the globe becomes a flat map: seen from straight above, with north up.
// It then zooms in the steps of the map tiles, so that they are as sharp as on openstreetmap.org.

// The height of the visible area in meters where the globe starts to flatten, and where it is flat.
const GLOBE_ABOVE = 15_000;
const FLAT_BELOW = 5_000;
// OpenStreetMap has no more detailed tiles than this.
const MAX_LEVEL = 19;
// Meters per pixel at the equator, for level 0 of the map tiles and of Cesium's globe.
const TILE_RESOLUTION = 156_543.034;
const GLOBE_RESOLUTION = TILE_RESOLUTION / 2;
const INPUT_MS = 1_500;
const SETTLE_AFTER_MS = 180;
const SETTLE_MS = 220;

// 0 for a globe, 1 for a flat map, and in between while it changes.
function flatness(visibleHeight) {
  const part = Math.min(1, Math.max(0, (GLOBE_ABOVE - visibleHeight) / (GLOBE_ABOVE - FLAT_BELOW)));
  return part * part * (3 - 2 * part);
}

// Meters per pixel when the tiles of this level have their natural size. Latitude in radians.
function tileResolution(level, latitude) {
  return (TILE_RESOLUTION * Math.cos(latitude)) / 2 ** level;
}

function tileLevel(resolution, latitude) {
  return Math.log2(tileResolution(0, latitude) / resolution);
}

// The level to stop at after zooming from one level to another. A small zoom moves one step.
function settledLevel(from, to) {
  const change = to - from;
  if (Math.abs(change) < 0.05) {
    return Math.min(MAX_LEVEL, Math.round(to));
  }
  const level = Math.abs(change) < 1 ? (change > 0 ? Math.ceil(to - 0.05) : Math.floor(to + 0.05)) : Math.round(to);
  return Math.min(MAX_LEVEL, level);
}

// Cesium's limit for how coarse the globe may be, chosen so that it uses the tiles with the nearest size.
// By default, it can stretch them to almost three times their size.
function sharpScreenSpaceError(latitude) {
  const ratio = (TILE_RESOLUTION * Math.cos(latitude)) / GLOBE_RESOLUTION;
  return Math.SQRT2 / 2 ** (Math.log2(ratio) - Math.round(Math.log2(ratio)));
}

function mix(a, b, part) {
  return a + (b - a) * part;
}

function createMapView({ viewer, Cesium }) {
  const { scene, camera } = viewer;
  const { canvas } = scene;
  const controls = scene.screenSpaceCameraController;
  const STRAIGHT_DOWN = -Math.PI / 2;
  let lastInput = -Infinity;
  let lastWheel = -Infinity;
  let pointer = null;
  // How the globe was seen before it became flat, to return to.
  let tilted = { heading: 0, pitch: Cesium.Math.toRadians(-60) };
  let startLevel = null;
  let settling = null;
  // The last time that the zoom was still changing. It slows down gradually after the wheel stops.
  let lastZoom = { level: null, time: 0 };

  // The visible height for a distance to the middle of the screen, and the other way around.
  const perMeter = () => 2 * Math.tan(camera.frustum.fovy / 2);
  const rangeFor = (level, latitude) => (tileResolution(level, latitude) * canvas.clientHeight) / perMeter();
  const levelAt = (range, latitude) => tileLevel((range * perMeter()) / canvas.clientHeight, latitude);

  function look() {
    const middle = camera.pickEllipsoid(new Cesium.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2));
    if (!middle) {
      return null;
    }
    const range = Cesium.Cartesian3.distance(camera.positionWC, middle);
    return { middle, range, flat: flatness(range * perMeter()) };
  }

  function lookDown(longitude, latitude, height) {
    camera.setView({
      destination: Cesium.Cartesian3.fromRadians(longitude, latitude, height),
      orientation: { heading: 0, pitch: STRAIGHT_DOWN, roll: 0 },
    });
  }

  function flatten({ middle, range, flat }) {
    if (flat === 1) {
      const { height } = camera.positionCartographic;
      const turned = Math.abs(Cesium.Math.negativePiToPi(camera.heading)) > 1e-4 || camera.pitch - STRAIGHT_DOWN > 1e-3;
      if (turned) {
        const below = Cesium.Cartographic.fromCartesian(middle);
        lookDown(below.longitude, below.latitude, camera.pitch - STRAIGHT_DOWN > 1e-3 ? range : height);
      }
      return;
    }
    const heading = mix(Cesium.Math.negativePiToPi(tilted.heading), 0, flat);
    const pitch = mix(tilted.pitch, STRAIGHT_DOWN, flat);
    camera.lookAt(middle, new Cesium.HeadingPitchRange(heading, pitch, range));
    camera.lookAtTransform(Cesium.Matrix4.IDENTITY);
  }

  // Glides to the nearest size at which the tiles are sharp. The place under the pointer stays there.
  function settle(level) {
    const { longitude, latitude, height } = camera.positionCartographic;
    const target = rangeFor(level, latitude);
    if (Math.abs(target / height - 1) < 0.002) {
      return;
    }
    const ground = pointer && camera.pickEllipsoid(pointer);
    const anchor = ground ? Cesium.Cartographic.fromCartesian(ground) : { longitude, latitude };
    settling = { started: performance.now(), from: { longitude, latitude, height }, target, anchor };
  }

  function continueSettling() {
    const { started, from, target, anchor } = settling;
    const part = Math.min(1, (performance.now() - started) / SETTLE_MS);
    const height = from.height * (target / from.height) ** (1 - (1 - part) ** 3);
    const scale = height / from.height;
    lookDown(
      anchor.longitude + (from.longitude - anchor.longitude) * scale,
      anchor.latitude + (from.latitude - anchor.latitude) * scale, height,
    );
    if (part === 1) {
      settling = null;
    }
  }

  scene.preRender.addEventListener(() => {
    const now = performance.now();
    const { latitude } = camera.positionCartographic;
    scene.globe.maximumScreenSpaceError = sharpScreenSpaceError(latitude);
    controls.minimumZoomDistance = rangeFor(MAX_LEVEL, latitude) * 0.98;
    if (settling) {
      continueSettling();
      return;
    }
    // Flights choose their own direction, so this only follows what the user does.
    if (now - lastInput > INPUT_MS) {
      startLevel = null;
      controls.enableTilt = controls.enableLook = (look()?.flat ?? 0) === 0;
      return;
    }
    const seen = look();
    if (!seen) {
      return;
    }
    controls.enableTilt = controls.enableLook = seen.flat === 0;
    if (seen.flat === 0) {
      tilted = { heading: camera.heading, pitch: Math.min(camera.pitch, Cesium.Math.toRadians(-20)) };
      startLevel = null;
      return;
    }
    flatten(seen);
    if (seen.flat < 1) {
      startLevel = null;
      return;
    }
    const level = levelAt(camera.positionCartographic.height, latitude);
    startLevel ??= level;
    if (Math.abs(level - lastZoom.level) > 0.002) {
      lastZoom = { level, time: now };
    }
    if (now - Math.max(lastWheel, lastZoom.time) > SETTLE_AFTER_MS && lastWheel > -Infinity) {
      settle(settledLevel(startLevel, level));
      lastWheel = -Infinity;
      startLevel = null;
    }
  });

  function noteInput(event) {
    lastInput = performance.now();
    settling = null;
    pointer = new Cesium.Cartesian2(event.offsetX, event.offsetY);
  }
  canvas.addEventListener("wheel", (event) => {
    noteInput(event);
    lastWheel = lastInput;
  }, { passive: true });
  canvas.addEventListener("pointermove", (event) => {
    if (event.buttons) {
      noteInput(event);
    }
  });

  return {
    stop() {
      settling = null;
      lastInput = -Infinity;
      camera.cancelFlight();
    },
    // After moving the camera without the mouse.
    update() {
      pointer = null;
      lastInput = lastWheel = performance.now();
    },
    // Flies to a sphere, tilted or from above depending on how close it ends.
    // Resolves to false when the flight is cancelled.
    fly(sphere, { pitch = -60, range = 0 } = {}) {
      const { latitude } = Cesium.Cartographic.fromCartesian(sphere.center);
      const fov = Math.min(camera.frustum.fovy, camera.frustum.fov);
      let distance = Math.max(range || sphere.radius / Math.sin(fov / 2), rangeFor(MAX_LEVEL, latitude));
      const flat = flatness(distance * perMeter());
      if (flat === 1) {
        distance = rangeFor(Math.min(MAX_LEVEL, Math.floor(levelAt(distance, latitude) + 0.05)), latitude);
      }
      tilted = { heading: 0, pitch: Cesium.Math.toRadians(pitch) };
      return new Promise((resolve) => {
        camera.flyToBoundingSphere(new Cesium.BoundingSphere(sphere.center, 1), {
          duration: 2.0,
          offset: new Cesium.HeadingPitchRange(0, mix(tilted.pitch, STRAIGHT_DOWN, flat), distance),
          complete: () => resolve(true),
          cancel: () => resolve(false),
        });
      });
    },
  };
}

if (typeof module !== "undefined") {
  module.exports = { MAX_LEVEL, flatness, settledLevel, sharpScreenSpaceError, tileLevel, tileResolution };
}
