const CesiumLib = window.Cesium;

const MAX_LOG_LINES = 14;
const debugEl = document.getElementById("debug-log");
const fatalEl = document.getElementById("fatal-error");

function debug(message, level = "info") {
  const line = `[${new Date().toLocaleTimeString()}] ${message}`;
  if (level === "error") {
    console.error("[Earth Explorer]", message);
  } else {
    console.log("[Earth Explorer]", message);
  }

  if (!debugEl) {
    return;
  }

  const existing = debugEl.textContent ? debugEl.textContent.split("\n") : [];
  existing.push(line);
  debugEl.textContent = existing.slice(-MAX_LOG_LINES).join("\n");
}

function showFatal(message) {
  if (!fatalEl) {
    return;
  }
  fatalEl.textContent = message;
  fatalEl.hidden = false;
}

window.addEventListener("error", (event) => {
  debug(`Window error: ${event.message}`, "error");
});

window.addEventListener("unhandledrejection", (event) => {
  debug(`Unhandled rejection: ${String(event.reason)}`, "error");
});

function parseLocationCommand(raw) {
  const input = raw.trim();
  if (!input) {
    return null;
  }

  const match = input.match(/^(show me|go to|fly to)\s+(.+)$/i);
  if (match) {
    return match[2].trim();
  }

  return input;
}

async function geocode(query) {
  const { result, error } = await window.earthExplorer.geocode(query);
  if (error) {
    throw new Error(error);
  }
  return result;
}

async function boot() {
  if (!CesiumLib) {
    throw new Error("Cesium failed to load from local node_modules.");
  }
  debug("Boot start");

  const globeContainer = document.getElementById("globe-container");
  const chatForm = document.getElementById("chat-form");
  const chatInput = document.getElementById("chat-input");
  const chatLog = document.getElementById("chat-log");
  const status = document.getElementById("backend-status");

  if (!globeContainer || !chatForm || !chatInput || !chatLog || !status) {
    throw new Error("Required DOM elements are missing.");
  }

  debug("Initializing Cesium viewer");

  const osmProvider = new CesiumLib.OpenStreetMapImageryProvider({
    url: "https://tile.openstreetmap.org/",
    credit: new CesiumLib.Credit(
      '© <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap contributors</a>',
      true
    ),
  });
  osmProvider.errorEvent.addEventListener((error) => {
    debug(`OSM imagery error: ${error.message || "unknown tile error"}`, "error");
  });

  const viewerOptions = {
    animation: false,
    baseLayer: new CesiumLib.ImageryLayer(osmProvider),
    baseLayerPicker: false,
    geocoder: false,
    homeButton: false,
    infoBox: false,
    navigationHelpButton: false,
    sceneModePicker: false,
    selectionIndicator: false,
    timeline: false,
    fullscreenButton: false,
    shouldAnimate: true,
  };

  const viewer = new CesiumLib.Viewer("globe-container", viewerOptions);
  viewer.scene.globe.baseColor = CesiumLib.Color.BLACK;

  viewer.scene.globe.enableLighting = true;
  viewer.camera.setView({
    destination: CesiumLib.Cartesian3.fromDegrees(0, 15, 22000000),
  });

  debug("Cesium viewer ready");

  const marker = viewer.entities.add({
    position: CesiumLib.Cartesian3.fromDegrees(0, 0, 0),
    point: {
      pixelSize: 10,
      color: CesiumLib.Color.fromCssColorString("#ff5f5f"),
      outlineColor: CesiumLib.Color.WHITE,
      outlineWidth: 2,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    show: false,
  });
  let activeShapeDataSource = null;
  let latestSearch = 0;

  function clearActiveShape() {
    if (activeShapeDataSource) {
      viewer.dataSources.remove(activeShapeDataSource, true);
      activeShapeDataSource = null;
    }
  }

  async function loadShape(feature) {
    if (feature.kind !== "shape" || !feature.geometry) {
      return null;
    }

    const geojsonFeature = {
      type: "Feature",
      geometry: feature.geometry,
      properties: {
        name: feature.display_name || "shape",
      },
    };

    const ds = await CesiumLib.GeoJsonDataSource.load(geojsonFeature, {
      stroke: CesiumLib.Color.fromCssColorString("#4fc3ff"),
      fill: CesiumLib.Color.fromCssColorString("#4fc3ff").withAlpha(0.24),
      strokeWidth: 3,
      clampToGround: true,
    });

    // Normalize styling across polygon and line features.
    ds.entities.values.forEach((entity) => {
      if (entity.polygon) {
        entity.polygon.outline = true;
        entity.polygon.outlineColor = CesiumLib.Color.fromCssColorString("#7fd6ff");
        entity.polygon.material = CesiumLib.Color.fromCssColorString("#4fc3ff").withAlpha(0.24);
      }
      if (entity.polyline) {
        entity.polyline.width = 4;
        entity.polyline.material = CesiumLib.Color.fromCssColorString("#7fd6ff");
      }
    });

    return ds;
  }

  function addMessage(text, role = "bot") {
    const bubble = document.createElement("div");
    bubble.className = `msg ${role}`;
    bubble.textContent = text;
    chatLog.appendChild(bubble);
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  debug("Scene initialized; drag to rotate and scroll to zoom to streets.");

  chatForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const raw = chatInput.value;
    const location = parseLocationCommand(raw);

    if (!location || chatInput.disabled) {
      return;
    }

    const search = ++latestSearch;
    viewer.camera.cancelFlight();
    addMessage(raw, "user");
    chatInput.value = "";
    status.textContent = `Looking for ${location}…`;

    try {
      debug(`Geocoding: ${location}`);
      const result = await geocode(location);
      if (search !== latestSearch) {
        return;
      }

      if (!result) {
        addMessage(`I could not find '${location}'. Try a more specific name.`);
        return;
      }

      const lat = Number(result.lat);
      const lon = Number(result.lon);
      const shape = await loadShape(result).catch((error) => {
        debug(`Could not load geometry: ${error.message}`, "error");
        return null;
      });
      if (search !== latestSearch) {
        return;
      }
      if (shape) {
        shape.show = false;
        await viewer.dataSources.add(shape);
        if (search !== latestSearch) {
          viewer.dataSources.remove(shape, true);
          return;
        }
      }

      clearActiveShape();
      const placePoint = CesiumLib.Cartesian3.fromDegrees(lon, lat, 0);
      marker.position = placePoint;
      marker.show = true;

      if (shape) {
        activeShapeDataSource = shape;
        shape.show = true;
        const moved = await viewer.flyTo(shape, {
          duration: 2.0,
          offset: new CesiumLib.HeadingPitchRange(0, CesiumLib.Math.toRadians(-50), 0),
        });
        if (search !== latestSearch) {
          return;
        }
        if (!moved) {
          clearActiveShape();
        }
      }
      if (!activeShapeDataSource) {
        viewer.camera.flyToBoundingSphere(new CesiumLib.BoundingSphere(placePoint, 1200), {
          duration: 2.0,
          offset: new CesiumLib.HeadingPitchRange(0, CesiumLib.Math.toRadians(-45), 9000),
        });
      }

      addMessage(`Showing ${result.display_name}`);
      debug(
        `Fly-to target lat=${lat.toFixed(4)} lon=${lon.toFixed(4)} mode=${activeShapeDataSource ? "shape" : "point"}`
      );
    } catch (error) {
      if (search === latestSearch) {
        addMessage(`Lookup failed. ${error.message}`);
        debug(`Geocode failed: ${error.message}`, "error");
      }
    } finally {
      if (search === latestSearch) {
        status.textContent = "";
      }
    }
  });

  let frames = 0;
  viewer.scene.preRender.addEventListener(() => {
    frames += 1;
    if (frames === 120) {
      debug("Render heartbeat OK (120 frames)");
    }
  });

  if (!window.earthExplorer) {
    status.textContent = "Launch Earth Explorer with npm start to use place search.";
    return;
  }
  try {
    const { error } = await window.earthExplorer.backendStatus();
    if (error) {
      status.textContent = error;
      return;
    }
    status.textContent = "";
    chatInput.disabled = false;
    chatForm.querySelector("button").disabled = false;
  } catch (error) {
    status.textContent = `Could not connect to the geocoding service. ${error.message}`;
  }
}

boot().catch((error) => {
  debug(`Boot failed: ${error.message}`, "error");
  showFatal(`Startup failed: ${error.message}`);
});
