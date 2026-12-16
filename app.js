const CesiumLib = window.Cesium;

const STARTING_MESSAGE = "Starting the geocoding service…";
const HOME_VIEW = { longitude: 0, latitude: 15, height: 22_000_000 };
const MAX_CAMERA_HEIGHT = 50_000_000;
const MAX_HISTORY = 20;
const MAX_LOG_LINES = 300;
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

// Calls the main process and turns a reported error into an exception.
async function call(method, ...args) {
  const { result, error } = await window.earthExplorer[method](...args);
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
  const suggestions = document.getElementById("suggestions");
  const modelsView = document.getElementById("models-view");
  const modelLabel = document.getElementById("active-model");

  if (!globeContainer || !chatForm || !chatInput || !chatLog || !status || !suggestions || !modelsView || !modelLabel) {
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

  const homePosition = CesiumLib.Cartesian3.fromDegrees(
    HOME_VIEW.longitude, HOME_VIEW.latitude, HOME_VIEW.height
  );
  viewer.camera.setView({ destination: homePosition });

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

  function cancelSearch() {
    latestSearch += 1;
    viewer.camera.cancelFlight();
    status.textContent = "";
  }

  function zoom(direction) {
    layout.showView("globe");
    cancelSearch();
    const { height } = viewer.camera.positionCartographic;
    if (direction === "in") {
      viewer.camera.zoomIn(height / 2);
    } else if (height < MAX_CAMERA_HEIGHT) {
      viewer.camera.zoomOut(height);
    }
  }

  // Resolves to false when the flight is cancelled, like viewer.flyTo.
  function flyToPositions(positions, options) {
    const points = positions.map(([lon, lat]) => CesiumLib.Cartesian3.fromDegrees(lon, lat));
    return new Promise((resolve) => {
      viewer.camera.flyToBoundingSphere(CesiumLib.BoundingSphere.fromPoints(points), {
        ...options,
        complete: () => resolve(true),
        cancel: () => resolve(false),
      });
    });
  }

  async function goTo(location) {
    layout.showView("globe");
    cancelSearch();
    const search = latestSearch;
    status.textContent = `Looking for ${location}…`;

    try {
      debug(`Geocoding: ${location}`);
      const result = await call("geocode", location);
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
        const flight = {
          duration: 2.0,
          offset: new CesiumLib.HeadingPitchRange(0, CesiumLib.Math.toRadians(-50), 0),
        };
        const positions = mainPositions(result.geometry, [lon, lat]);
        const moved = positions
          ? await flyToPositions(positions, flight)
          : await viewer.flyTo(shape, flight);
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
          offset: new CesiumLib.HeadingPitchRange(0, CesiumLib.Math.toRadians(-45), pointRange(result.feature_type)),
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
  }

  let activeModel = null;
  let history = [];

  function setActiveModel(name) {
    if (name !== activeModel) {
      history = [];
    }
    activeModel = name;
    modelLabel.textContent = name ? `Using ${name}` : "";
    modelLabel.hidden = !name;
  }

  async function useModel(name) {
    try {
      await call("useModel", name);
      setActiveModel(name);
      panel.setActive(name);
      addMessage(name ? `Now chatting with ${name}.` : "No chat model. Plain text searches for places.");
    } catch (error) {
      addMessage(`Could not change the model. ${error.message}`);
    }
  }

  const panel = createModelPanel({
    element: modelsView,
    call,
    onUse: useModel,
    onChange: ({ active }) => setActiveModel(active),
  });
  layout.onShow((view) => {
    if (view === "models") {
      panel.load().catch((error) => debug(`Could not load the models: ${error.message}`, "error"));
    }
  });

  async function chooseModel(wanted) {
    const name = wanted.toLowerCase();
    if (!name) {
      layout.showView("models");
      return;
    }
    if (name === "off") {
      await useModel(null);
      return;
    }
    try {
      const { servers } = await panel.load();
      const choices = servers.flatMap((server) => server.models.map((value) => ({ value, server })));
      const exact = choices.filter(({ value, server }) =>
        [value, server.model].some((text) => text?.toLowerCase() === name));
      const found = exact.length ? exact : choices.filter(({ value }) => value.toLowerCase().includes(name));
      if (found.length !== 1) {
        layout.showView("models");
        addMessage(`${found.length ? "Several models match" : "No model matches"} '${wanted}'. Choose one from the list.`);
      } else if (!found[0].server.ready) {
        addMessage(`${found[0].value} is not available. ${found[0].server.status}`);
      } else {
        await useModel(found[0].value);
      }
    } catch (error) {
      addMessage(`Could not load the models. ${error.message}`);
    }
  }

  async function restoreModel() {
    try {
      const { active, servers } = await panel.load();
      const server = servers.find(({ models }) => models.includes(active));
      if (active && !server?.ready) {
        addMessage(`${active} is not available right now. ${server?.status ?? "Its server may not be running."}`);
      }
    } catch (error) {
      addMessage(`Could not load the models. ${error.message}`);
    }
  }

  async function ask(text) {
    cancelSearch();
    const search = latestSearch;
    const model = activeModel;
    const question = { role: "user", content: text };
    status.textContent = `Waiting for ${model}…`;
    try {
      const { reply, place } = await call("chat", model, [...history, question]);
      if (search !== latestSearch || model !== activeModel) {
        return;
      }
      const answer = { role: "assistant", content: reply || `Showing ${place} on the globe.` };
      history = [...history, question, answer].slice(-MAX_HISTORY);
      if (reply) {
        addMessage(reply);
      }
      if (place) {
        await goTo(place);
      }
    } catch (error) {
      if (search === latestSearch) {
        addMessage(`${model} could not answer. ${error.message}`);
      }
    } finally {
      if (search === latestSearch) {
        status.textContent = "";
      }
    }
  }

  const actions = {
    go: goTo,
    zoom,
    home() {
      layout.showView("globe");
      cancelSearch();
      viewer.camera.flyTo({ destination: homePosition, duration: 2.0 });
    },
    clear() {
      layout.showView("globe");
      cancelSearch();
      clearActiveShape();
      marker.show = false;
    },
    model: chooseModel,
    diagnostics() {
      layout.showView("diagnostics");
    },
    help() {
      addMessage(helpText());
    },
    async bye() {
      addMessage("Goodbye!");
      const { error } = await window.earthExplorer.quit();
      if (error) {
        addMessage(error);
      }
    },
  };

  let selected = 0;

  function renderSuggestions() {
    const matches = suggestCommands(chatInput.value);
    selected = Math.max(0, Math.min(selected, matches.length - 1));
    suggestions.replaceChildren(...matches.map((command, index) => {
      const option = document.createElement("div");
      option.id = `suggestion-${command.name}`;
      option.className = "suggestion";
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", String(index === selected));
      const usage = document.createElement("code");
      usage.textContent = commandUsage(command);
      option.append(usage, command.description);
      // Keep the focus in the input while clicking.
      option.addEventListener("mousedown", (event) => event.preventDefault());
      option.addEventListener("click", () => complete(command));
      return option;
    }));
    suggestions.hidden = matches.length === 0;
    chatInput.setAttribute("aria-expanded", String(matches.length > 0));
    if (matches.length) {
      chatInput.setAttribute("aria-activedescendant", `suggestion-${matches[selected].name}`);
    } else {
      chatInput.removeAttribute("aria-activedescendant");
    }
    return matches;
  }

  function hideSuggestions() {
    suggestions.hidden = true;
    chatInput.setAttribute("aria-expanded", "false");
    chatInput.removeAttribute("aria-activedescendant");
  }

  function complete(command) {
    chatInput.value = `/${command.name}${command.argument && !command.optional ? " " : ""}`;
    hideSuggestions();
    chatInput.focus();
  }

  chatInput.addEventListener("input", () => {
    selected = 0;
    renderSuggestions();
  });
  chatInput.addEventListener("blur", hideSuggestions);
  chatInput.addEventListener("keydown", (event) => {
    if (suggestions.hidden || event.isComposing) {
      return;
    }
    const matches = suggestCommands(chatInput.value);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      selected = (selected + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length;
      renderSuggestions();
    } else if (event.key === "Tab" && !event.shiftKey) {
      event.preventDefault();
      complete(matches[selected]);
    } else if (event.key === "Enter" && !parseInput(chatInput.value)?.name) {
      // Enter completes a partly typed command and runs a complete one.
      event.preventDefault();
      complete(matches[selected]);
    } else if (event.key === "Escape") {
      hideSuggestions();
    }
  });

  chatForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const raw = chatInput.value;
    const command = parseInput(raw);
    if (!command || chatInput.disabled) {
      return;
    }

    addMessage(raw, "user");
    chatInput.value = "";
    hideSuggestions();
    if (command.error) {
      addMessage(command.error);
      return;
    }
    if (command.plain && activeModel) {
      await ask(command.plain);
    } else {
      await actions[command.name](command.argument);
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
  // Commands work without the backend; place searches wait until it is ready.
  chatInput.disabled = false;
  chatForm.querySelector("button").disabled = false;
  try {
    const { error } = await window.earthExplorer.backendStatus();
    if (error) {
      status.textContent = error;
    } else if (status.textContent === STARTING_MESSAGE) {
      status.textContent = "";
    }
    if (!error) {
      await restoreModel();
    }
  } catch (error) {
    status.textContent = `Could not connect to the geocoding service. ${error.message}`;
  }
}

boot().catch((error) => {
  debug(`Boot failed: ${error.message}`, "error");
  showFatal(`Startup failed: ${error.message}`);
});
