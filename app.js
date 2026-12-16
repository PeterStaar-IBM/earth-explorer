const CesiumLib = window.Cesium;

const STARTING_MESSAGE = "Starting the geocoding service…";
const HOME_VIEW = { longitude: 0, latitude: 15, height: 22_000_000 };
const MAX_CAMERA_HEIGHT = 50_000_000;
const MAX_HISTORY = 20;
const MAX_LOG_LINES = 300;
const debugEl = document.getElementById("diagnostics-view");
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
  debugEl.scrollTop = debugEl.scrollHeight;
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
  let latestAnswer = 0;
  let answering = false;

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
    return bubble;
  }

  debug("Scene initialized; drag to rotate and scroll to zoom to streets.");

  function cancelSearch() {
    latestSearch += 1;
    viewer.camera.cancelFlight();
    status.textContent = "";
  }

  // Stops what the previous message started, including a reply that is being written.
  function cancelAll() {
    cancelSearch();
    latestAnswer += 1;
    if (answering) {
      answering = false;
      call("stopChat").catch((error) => debug(error.message, "error"));
    }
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
    const thinking = panel.choices().find((item) => item.name === name)?.thinking;
    const level = thinking?.level ?? thinking?.default;
    modelLabel.textContent = name ? `Using ${name}${level ? ` · thinking: ${level}` : ""}` : "";
    modelLabel.hidden = !name;
  }

  const panel = createModelPanel({
    element: modelsView,
    call,
    onUse: (name) => useModel(name).catch((error) => addMessage(error.message)),
    onChange: ({ active }) => setActiveModel(active),
  });

  async function useModel(name) {
    cancelAll();
    await call("useModel", name);
    setActiveModel(name);
    panel.setActive(name);
    if (!name) {
      addMessage("No chat model. Plain text searches for places.");
      return;
    }
    const { known, modes } = panel.choices().find((item) => item.name === name) ?? {};
    addMessage(`Now chatting with ${name}.${known && !modes.includes("Tools")
      ? " It doesn't support tools, so it can't move the globe." : ""}`);
  }

  async function changeModels(wanted) {
    const text = wanted.toLowerCase();
    try {
      if (!text) {
        layout.showView("models");
        await panel.load();
        return;
      }
      if (text === "off") {
        await useModel(null);
        return;
      }

      // A number refers to the list on screen, so use that list as it is.
      const numbered = /^\d+$/.test(text) && panel.choices()[Number(text) - 1];
      if (!numbered) {
        await panel.load();
      }
      const choices = panel.choices();
      const exact = choices.filter(({ name, id }) => [name, id].some((item) => item.toLowerCase() === text));
      const partial = choices.filter(({ name }) => name.toLowerCase().includes(text));
      const found = numbered ? [numbered] : exact.length ? exact : partial;
      if (found.length !== 1) {
        layout.showView("models");
        addMessage(`${found.length ? "Several models match" : "No model matches"} '${wanted}'. Choose one from the list.`);
      } else if (!found[0].ready) {
        addMessage(`${found[0].name} is not available. ${found[0].chat ? found[0].server.status : "It can't chat."}`);
      } else {
        await useModel(found[0].name);
      }
    } catch (error) {
      addMessage(error.message);
    }
  }

  async function restoreModel() {
    try {
      const { active, servers } = await panel.load();
      const server = servers.find(({ models }) => models.some(({ name }) => name === active));
      if (active && !server?.ready) {
        addMessage(`${active} is not available right now. ${server?.status ?? "Its server may not be running."}`);
      }
    } catch (error) {
      addMessage(`Could not load the models. ${error.message}`);
    }
  }

  async function ask(text) {
    cancelAll();
    const current = latestAnswer;
    const model = activeModel;
    const question = { role: "user", content: text };
    let bubble = null;
    status.textContent = `Waiting for ${model}…`;

    function write(content) {
      // Follow the reply, unless the user scrolled up to read.
      const following = chatLog.scrollHeight - chatLog.scrollTop - chatLog.clientHeight < 40;
      bubble ??= addMessage("");
      bubble.textContent = content;
      if (following) {
        chatLog.scrollTop = chatLog.scrollHeight;
      }
    }

    answering = true;
    let written = "";
    let place = null;
    let flight = null;
    try {
      const { reply } = await call("chat", model, [...history, question], (event) => {
        if (current !== latestAnswer) {
          return;
        }
        if (event.place) {
          place = event.place;
          flight = goTo(place).then(() => {
            if (current === latestAnswer && answering) {
              status.textContent = `${model} is writing…`;
            }
          });
        } else if (event.thinking) {
          status.textContent = `${model} is thinking…`;
        } else if (event.text) {
          status.textContent = `${model} is writing…`;
          written += event.text;
          write(written);
        }
      });
      if (current !== latestAnswer) {
        return;
      }
      const answer = { role: "assistant", content: reply || `Showing ${place} on the globe.` };
      history = [...history, question, answer].slice(-MAX_HISTORY);
      if (reply) {
        write(reply);
      }
      answering = false;
      await flight;
    } catch (error) {
      if (current === latestAnswer) {
        addMessage(`${model} could not finish. ${error.message}`);
      }
    } finally {
      if (current === latestAnswer) {
        answering = false;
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
    globe() {
      layout.showView("globe");
    },
    model: changeModels,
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
  let navigated = false;

  function renderSuggestions() {
    const matches = suggestCommands(chatInput.value);
    selected = Math.max(0, Math.min(selected, matches.length - 1));
    suggestions.replaceChildren(...matches.map((command, index) => {
      const option = document.createElement("div");
      option.id = `suggestion-${index}`;
      option.className = "suggestion";
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", String(index === selected));
      const usage = document.createElement("code");
      usage.textContent = command.usage;
      option.append(usage, command.description);
      // Keep the focus in the input while clicking.
      option.addEventListener("mousedown", (event) => event.preventDefault());
      option.addEventListener("click", () => complete(command));
      return option;
    }));
    suggestions.hidden = matches.length === 0;
    chatInput.setAttribute("aria-expanded", String(matches.length > 0));
    if (matches.length) {
      chatInput.setAttribute("aria-activedescendant", `suggestion-${selected}`);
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
    chatInput.value = command.text;
    hideSuggestions();
    chatInput.focus();
  }

  chatInput.addEventListener("input", () => {
    selected = 0;
    navigated = false;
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
      navigated = true;
      selected = (selected + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length;
      renderSuggestions();
    } else if (event.key === "Tab" && !event.shiftKey) {
      event.preventDefault();
      complete(matches[selected]);
    } else if (event.key === "Enter" && (navigated || !parseInput(chatInput.value)?.name)) {
      // Enter completes a chosen or partly typed command, and runs a complete one.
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
    if (["go", "zoom", "home", "clear"].includes(command.name)) {
      cancelAll();
    }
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
