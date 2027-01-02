const CesiumLib = window.Cesium;

const STARTING_MESSAGE = "Starting the geocoding service…";
const HOME_VIEW = { longitude: 0, latitude: 15, height: 22_000_000 };
const MAX_CAMERA_HEIGHT = 50_000_000;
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
  const chats = document.getElementById("chats");
  const sessionBar = document.getElementById("session-bar");
  const status = document.getElementById("backend-status");
  const activity = document.getElementById("activity");
  const elapsed = document.getElementById("elapsed");
  const suggestions = document.getElementById("suggestions");
  const modelsView = document.getElementById("models-view");
  const modelLabel = document.getElementById("active-model");
  const agentButton = document.getElementById("active-agent");
  const modelName = document.getElementById("active-model-name");
  const agentsView = document.getElementById("agents-view");
  const sessionLabel = document.getElementById("session-id");
  const servicesView = document.getElementById("services-view");
  const toolsView = document.getElementById("tools-view");
  const settingsView = document.getElementById("settings-view");
  const sessionsView = document.getElementById("sessions-view");
  const assetsView = document.getElementById("assets-view");
  const libraryView = document.getElementById("library-view");
  const jobsView = document.getElementById("jobs-view");
  const collectionsView = document.getElementById("collections-view");
  const resultList = document.getElementById("results");

  if (![globeContainer, chatForm, chatInput, chats, sessionBar, status, suggestions, modelsView, modelLabel, agentButton, modelName, agentsView,
    servicesView, toolsView, settingsView, sessionsView, assetsView, libraryView, jobsView, collectionsView, resultList].every(Boolean)) {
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
    // Use all pixels of high-resolution screens.
    useBrowserRecommendedResolution: false,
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
  const mapView = createMapView({ viewer, Cesium: CesiumLib });
  const circleEntities = [];

  // Draws the circles of the current map, each with its center and radius.
  function drawCircles(circles) {
    circleEntities.splice(0).forEach((entity) => viewer.entities.remove(entity));
    const color = CesiumLib.Color.fromCssColorString("#7b2cbf");
    for (const circle of circles) {
      const { lat, lon, label } = circle;
      const ring = circlePositions(circle).map(([x, y]) => CesiumLib.Cartesian3.fromDegrees(x, y));
      const text = {
        text: label, font: "26px sans-serif", scale: 0.5, fillColor: CesiumLib.Color.WHITE,
        outlineColor: color, outlineWidth: 8, style: CesiumLib.LabelStyle.FILL_AND_OUTLINE,
        pixelOffset: new CesiumLib.Cartesian2(0, -12), disableDepthTestDistance: 2_000_000,
      };
      circleEntities.push(
        viewer.entities.add({
          polygon: { hierarchy: ring.slice(0, -1), material: color.withAlpha(0.08) },
          polyline: { positions: ring, width: 3, material: color, clampToGround: true },
        }),
        viewer.entities.add({ position: ring[0], label: text }),
        viewer.entities.add({
          position: CesiumLib.Cartesian3.fromDegrees(lon, lat),
          point: { pixelSize: 7, color, outlineColor: CesiumLib.Color.WHITE, outlineWidth: 2, disableDepthTestDistance: 2_000_000 },
        }),
      );
    }
  }

  // What was placed on maps of documents: their areas, lines and points, and dashed the edge of the map.
  const shapeEntities = [];

  function drawShapes(shapes) {
    shapeEntities.splice(0).forEach((entity) => viewer.entities.remove(entity));
    for (const { type, name, edge, positions } of shapes.flatMap(({ features }) => features)) {
      const color = CesiumLib.Color.fromCssColorString(edge ? "#3d4451" : "#d6006c");
      const places = positions.map(([lon, lat]) => CesiumLib.Cartesian3.fromDegrees(lon, lat));
      const label = {
        text: name, font: "26px sans-serif", scale: 0.5, fillColor: CesiumLib.Color.WHITE, outlineColor: color, outlineWidth: 8,
        style: CesiumLib.LabelStyle.FILL_AND_OUTLINE, pixelOffset: new CesiumLib.Cartesian2(0, -14), disableDepthTestDistance: 2_000_000,
      };
      if (type === "point") {
        shapeEntities.push(viewer.entities.add({
          position: places[0], label,
          point: { pixelSize: 8, color, outlineColor: CesiumLib.Color.WHITE, outlineWidth: 2, disableDepthTestDistance: 2_000_000 },
        }));
        continue;
      }
      const ring = type === "polygon" ? [...places, places[0]] : places;
      shapeEntities.push(viewer.entities.add({
        ...(type === "polygon" && !edge ? { polygon: { hierarchy: places, material: color.withAlpha(0.15) } } : {}),
        polyline: { positions: ring, width: edge ? 2 : 3, clampToGround: true,
          material: edge ? new CesiumLib.PolylineDashMaterialProperty({ color }) : color },
      }), viewer.entities.add({ position: places[0], label }));
    }
  }

  const shapePositions = (shapes) => shapes.flatMap(({ features }) => features.flatMap(({ positions }) => positions));

  // A single point has no size to fly to.
  function flyToShapes(shapes) {
    const sphere = sphereAround(shapePositions(shapes));
    return sphere.radius > 100 ? mapView.fly(sphere) : mapView.fly(new CesiumLib.BoundingSphere(sphere.center, 1), { pitch: -60, range: 20_000 });
  }

  const results = createResults({ element: resultList, viewer, Cesium: CesiumLib, fly: mapView.fly });
  let activeShapeDataSource = null;
  // Changes whenever the globe is asked to show something else.
  let latestView = 0;
  // Until when the globe flies to something new.
  let flyingUntil = 0;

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

  debug("Scene initialized; drag to rotate and scroll to zoom to streets.");

  function stopFlight() {
    mapView.stop();
    return ++latestView;
  }

  function zoom(direction) {
    layout.showView("globe");
    stopFlight();
    const { height } = viewer.camera.positionCartographic;
    if (direction === "in") {
      viewer.camera.zoomIn(height / 2);
    } else if (height < MAX_CAMERA_HEIGHT) {
      viewer.camera.zoomOut(height);
    }
    mapView.update();
  }

  function sphereAround(positions) {
    return CesiumLib.BoundingSphere.fromPoints(positions.map(([lon, lat]) => CesiumLib.Cartesian3.fromDegrees(lon, lat)));
  }

  // Highlights a place and flies there, unless the camera should stay where it is.
  async function showPlace(result, view, fly = true) {
    const lat = Number(result.lat);
    const lon = Number(result.lon);
    const shape = await loadShape(result).catch((error) => {
      debug(`Could not load geometry: ${error.message}`, "error");
      return null;
    });
    if (view !== latestView) {
      return;
    }
    if (shape) {
      shape.show = false;
      await viewer.dataSources.add(shape);
      if (view !== latestView) {
        viewer.dataSources.remove(shape, true);
        return;
      }
    }

    clearActiveShape();
    const placePoint = CesiumLib.Cartesian3.fromDegrees(lon, lat, 0);
    marker.position = placePoint;
    // Among results, a dot in the middle of an area would look like one of them.
    marker.show = !(shape && results.any);

    if (shape) {
      activeShapeDataSource = shape;
      shape.show = true;
    }
    if (!fly) {
      return;
    }
    if (shape) {
      const positions = mainPositions(result.geometry, [lon, lat]) ?? allPositions(result.geometry);
      const moved = await mapView.fly(sphereAround(positions), { pitch: -50 });
      if (view !== latestView) {
        return;
      }
      if (!moved) {
        clearActiveShape();
      }
    }
    if (!activeShapeDataSource) {
      mapView.fly(new CesiumLib.BoundingSphere(placePoint, 1), { pitch: -45, range: pointRange(result.feature_type) });
    }
    debug(
      `Fly-to target lat=${lat.toFixed(4)} lon=${lon.toFixed(4)} mode=${activeShapeDataSource ? "shape" : "point"}`
    );
  }

  async function goTo(location) {
    const session = active;
    layout.showView("globe");
    stopFlight();
    const isWanted = session.beginSearch();
    session.setStatus(`Looking for ${location}…`);

    try {
      debug(`Geocoding: ${location}`);
      const result = await call("geocode", session.id, location);
      if (!isWanted()) {
        return;
      }
      if (!result) {
        session.addMessage(`I could not find '${location}'. Try a more specific name.`);
      } else {
        session.addMessage(`Showing ${result.display_name}`);
        session.record({
          type: "place", name: result.display_name, lat: Number(result.lat), lon: Number(result.lon),
        }, result);
        session.changeMap({ place: result });
      }
    } catch (error) {
      if (isWanted()) {
        session.addMessage(`Lookup failed. ${error.message}`);
        debug(`Geocode failed: ${error.message}`, "error");
      }
    } finally {
      if (isWanted()) {
        session.setStatus("");
      }
    }
  }

  async function showResults({ sets, keep, place }, circles, view) {
    const positions = [...results.show(sets, keep), ...circles.flatMap((circle) => circlePositions(circle))];
    if (place) {
      await showPlace(place, view);
      return;
    }
    clearActiveShape();
    marker.show = false;
    await mapView.fly(sphereAround(positions));
  }

  function clearMap() {
    drawCircles([]);
    drawShapes([]);
    clearActiveShape();
    marker.show = false;
    results.clear();
  }

  function reportMapError(error) {
    debug(`Could not change the map: ${error.message}`, "error");
  }

  // Does what a tool asks for on the globe. Other sessions show their map when they are opened.
  // asked: for a tool, the moves of the user when the question was asked. Who went elsewhere since, or is editing,
  // stays there, and the globe is ready behind it.
  function changeMap(session, event, asked = null) {
    if (asked !== null && layout.activeView !== "globe" && leftView.held({ session, asked, view: "globe" })) {
      session.offer("Show on the globe", () => openDestination({ view: "globe" }, true));
    } else if (session === active) {
      layout.showView("globe");
    }
    if (session !== active) {
      return;
    }
    const view = stopFlight();
    flyingUntil = performance.now() + 3000;
    const { circles, shapes } = session.map;
    drawCircles(circles);
    drawShapes(shapes);
    if (event.shapes) {
      flyToShapes(shapes);
    } else if (event.circle) {
      mapView.fly(sphereAround(circles.flatMap((circle) => circlePositions(circle))));
    } else if (event.place) {
      showPlace(event.place, view).catch(reportMapError);
    } else if (event.markers) {
      showResults(event.markers, circles, view).catch(reportMapError);
    } else {
      clearMap();
    }
  }

  // Shows the map of the session as it was left, or flies to what is new on it.
  function drawMap({ map, camera }) {
    const view = stopFlight();
    clearMap();
    if (camera) {
      viewer.camera.setView(camera);
    } else {
      flyingUntil = performance.now() + 3000;
    }
    const { sets, place, circles, shapes } = map;
    drawCircles(circles);
    drawShapes(shapes);
    if (sets.length && !place && !camera) {
      showResults({ sets }, circles, view).catch(reportMapError);
      return;
    }
    if (shapes.length && !sets.length && !place && !camera) {
      flyToShapes(shapes);
    } else if (circles.length && !sets.length && !place && !camera) {
      mapView.fly(sphereAround(circles.flatMap((circle) => circlePositions(circle))));
    }
    if (sets.length) {
      results.show(sets, false);
    }
    if (place) {
      showPlace(place, view, !camera).catch(reportMapError);
    }
  }

  // The sessions that are open, by ID. One of them is on screen.
  const open = new Map();
  let active = null;
  // The home folder: the chat shows the paths in it as ~/….
  let homeFolder = "";
  let latestOpening = 0;

  function addSession(options) {
    const session = createConversation({
      ...options, call, debug, onChange: updateSession, onMap: changeMap, onTable: openTable, onDocument: openDocument, onChart: showChartRows,
      onCollection: (wanted) => openCollection(wanted), onNavigate: navigate, onLibraryChanged: () => refreshLibrary(),
      // An answer that stopped at the most steps with tools goes on with its own agent, as if the user had asked it
      // to. The next question is for the chosen agent again.
      onContinue: ({ agent, text }) => {
        if (!chatInput.disabled) {
          addMessage(text, "user");
          ask(text, agent).catch(showError);
        }
      },
      onJobCard: (conversation, bubble, number, restored) => {
        if (!restored) {
          conversation.started = true;
        }
        showJobCard(conversation, bubble, number, restored);
      },
      onShowJob: showJob,
      home: () => homeFolder, screen: whatIsOnScreen,
    });
    open.set(session.id, session);
    chats.append(session.element);
    return session;
  }

  function updateSession(session) {
    if (session === active) {
      // The whole ID, to give in the chat or to /sessions; a log from before sessions had an ID has none.
      const known = typeof session.id === "string" && !session.id.startsWith("file:");
      sessionLabel.replaceChildren(...(known ? ["Session ", Object.assign(document.createElement("code"), { textContent: session.id })] : []));
      sessionLabel.hidden = !known;
      status.textContent = session.status;
      drawActivity();
    }
    if (active) {
      sessionMenu.update();
    }
  }

  // Shows how long the current step takes. Short waits need no number.
  function drawActivity() {
    activity.classList.toggle("busy", Boolean(active?.status));
    const seconds = active?.status ? Math.floor((performance.now() - active.statusSince) / 1000) : 0;
    elapsed.textContent = seconds < 2 ? "" : seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  }
  setInterval(drawActivity, 1000);

  function showSession(session) {
    leftView.moved();
    latestOpening += 1;
    layout.showView("globe");
    if (session === active) {
      chatInput.focus();
      return;
    }
    if (active) {
      const { position, direction, up } = viewer.camera;
      // While the globe is still flying to something new, remember that instead.
      active.camera = performance.now() < flyingUntil ? null
        : { destination: position.clone(), orientation: { direction: direction.clone(), up: up.clone() } };
      active.draft = chatInput.value;
      active.hide();
      if (!active.started) {
        // Nothing was asked in it, so it isn't worth keeping.
        open.delete(active.id);
        active.element.remove();
      }
    }
    active = session;
    session.show();
    chatInput.value = session.draft;
    fitInput();
    hideSuggestions();
    updateSession(session);
    drawModelLabel();
    agentPanel.redraw();
    showToolsOfAgent();
    prepareSoon();
    drawMap(session);
    chatInput.focus();
  }

  async function newSession() {
    const opening = ++latestOpening;
    if (active && !active.started) {
      showSession(active);
      return;
    }
    const id = await call("newSession");
    if (opening === latestOpening) {
      const session = addSession({ id });
      session.setAgent(agentPanel.standard());
      showSession(session);
    }
  }

  // Continues a session from this run, or one that was saved earlier.
  async function openSession({ id, file, title }) {
    if (open.has(id)) {
      showSession(open.get(id));
      return;
    }
    const opening = ++latestOpening;
    const { entries } = await call("openSession", file);
    if (opening !== latestOpening) {
      return;
    }
    const session = addSession({ id, title, started: true });
    session.restore(entries);
    showSession(session);
    session.setStatus("Loading the map…");
    const isWanted = session.beginSearch();
    try {
      const { map, complete } = await restoreMap(entries, (entry) =>
        entry.assets ? call("assetMarkers", entry.assets, entry.selection) : call("sessionData", file, entry.data));
      if (!isWanted()) {
        return;
      }
      if (!complete) {
        session.addBubble("Some results can't be shown on the map, because their dataset was deleted or never saved.", "note");
      }
      session.map = map;
      session.camera = null;
      if (session === active) {
        drawMap(session);
      }
    } finally {
      if (isWanted()) {
        session.setStatus("");
      }
    }
  }

  function showError(error) {
    active.addMessage(error.message);
  }

  const sessionMenu = createSessionMenu({
    element: sessionBar,
    call,
    getActive: () => active,
    getOpen: () => [...open.values()],
    onOpen: (item) => openSession(item).catch(showError),
    onNew: () => newSession().catch(showError),
    onAll: () => actions.sessions(),
  });

  function addMessage(text, role) {
    active.addMessage(text, role);
  }

  let activeModel = null;

  // The chosen level, or else the server's default. Null if it isn't known.
  function thinkingLevel(name) {
    const thinking = panel.choices().find((item) => item.name === name)?.thinking;
    return thinking?.level ?? thinking?.default ?? null;
  }

  function setActiveModel(name) {
    activeModel = name;
    drawModelLabel();
  }

  let preparing = null;

  // The agent of the session, and the model that it answers with.
  function activeAgent() {
    return agentPanel.agents().find(({ id }) => id === active?.agent) ?? null;
  }

  function drawModelLabel() {
    const agent = activeAgent();
    // Without a chat model no agent answers, also not one with a model of its own: /model off is for all of them.
    const name = activeModel && agentLabel(agent, activeModel);
    const level = agent?.settings.thinking && !agent.problems.length ? agent.settings.thinking : thinkingLevel(name);
    const facts = panel.choices().find((item) => item.name === name)?.facts ?? {};
    // An agent of the user can be removed while sessions still have it.
    agentButton.textContent = agent?.title ?? "Choose an agent";
    modelName.textContent = ["", ...(name ? ["Using " + name, ...modelFacts(facts), level && `thinking: ${level}`,
      preparing === name && "getting ready…"] : ["no chat model"])].filter((part) => part || part === "").join(" · ");
    modelLabel.hidden = !agentPanel.agents().length;
  }

  // What was made ready last: the agent, its model and the day, which is in the prompt. Null after any change of
  // the agents, the tools, the services or the models.
  let prepared = null;
  let prepareTimer = null;
  let latestPreparation = 0;

  // Makes the agent of the session ready once the user stays with it: going through sessions or agents quickly
  // prepares only the last one, and a question first needs no preparation at all.
  function prepareSoon(changed = false) {
    clearTimeout(prepareTimer);
    if (changed) {
      prepared = null;
    }
    prepareTimer = setTimeout(() => {
      const agent = activeAgent();
      const name = activeModel && agentLabel(agent, activeModel);
      const wanted = JSON.stringify([agent?.id, name, new Date().toDateString()]);
      if (agent && name && wanted !== prepared) {
        prepared = wanted;
        prepareModel(name);
      }
    }, 600);
  }

  // Loads the model in the background, so that the first answer is faster. Questions can already be asked.
  async function prepareModel(name) {
    const current = ++latestPreparation;
    preparing = name;
    drawModelLabel();
    const started = performance.now();
    try {
      await call("prepare", active.id, name, active.agent);
      debug(`${name} was ready after ${((performance.now() - started) / 1000).toFixed(1)} s`);
    } catch (error) {
      if (current === latestPreparation) {
        prepared = null;
      }
      debug(`Could not prepare ${name}: ${error.message}`, "error");
    } finally {
      if (current === latestPreparation) {
        preparing = null;
        drawModelLabel();
      }
    }
  }

  // Uses an agent in the open session, from its next question. An answer that is being written goes on.
  function useAgent({ id, title }) {
    if (active.agent === id) {
      addMessage(`${title} already answers in this session.`);
      return;
    }
    active.setAgent(id);
    const own = activeModel ? "" : " It needs a chat model first: type /model.";
    addMessage(active.answering ? `${title} answers from your next question.${own}` : `${title} answers in this session now.${own}`);
    drawModelLabel();
    agentPanel.redraw();
    showToolsOfAgent();
    prepareSoon();
  }

  // The Tools view, when it is open, is about the agent of the session.
  function showToolsOfAgent() {
    if (!toolsView.classList.contains("hidden-view")) {
      toolPanel.load();
    }
  }

  async function changeAgents(wanted) {
    if (wanted) {
      await agentPanel.refresh();
      const { agent, problem } = findAgent(agentPanel.agents(), wanted);
      if (agent) {
        useAgent(agent);
        return;
      }
      addMessage(problem);
    }
    layout.showView("agents");
    await agentPanel.load();
  }

  const agentPanel = createAgentPanel({
    element: agentsView, call,
    getActive: () => active?.agent, getModel: () => activeModel,
    getModels: () => panel.choices().filter(({ chat }) => chat).map(({ name }) => name),
    onUse: useAgent,
    onChange: () => {
      drawModelLabel();
      prepareSoon(true);
    },
  });
  agentButton.addEventListener("click", () => changeAgents("").catch(showError));
  const servicePanel = createServicePanel({ element: servicesView, call });
  // The presets that --model can use on this computer, for the suggestions: loaded at the start, and again with
  // /services, as a setup or a job can add one.
  let vlmPresets = [];
  async function loadVlmPresets() {
    try {
      vlmPresets = (await call("vlmModels")).presets ?? [];
    } catch {
      vlmPresets = [];
    }
  }
  loadVlmPresets();
  const toolPanel = createToolPanel({
    element: toolsView, call, context: () => [active?.agent, activeModel], onChange: () => prepareSoon(true),
  });
  const settingsPanel = createSettingsPanel({ element: settingsView, call });
  const sessionPanel = createSessionPanel({
    element: sessionsView,
    call,
    isOpen: (id) => open.get(id) === active ? "current" : open.has(id) ? "open" : null,
    onOpen: (session) => openSession(session).catch(showError),
  });
  // What a tool asks for with show_view, checked by the backend. The views are those of the commands.
  async function openDestination(destination, byUser = false) {
    if (byUser) {
      const { outcome, reason } = await leftView.choose(destination);
      if (outcome === "failed" || outcome === "deferred") {
        addMessage(outcome === "deferred" ? "Save or cancel what you are editing first." : `Could not open ${destinationName(destination)}.${reason ? ` ${reason}` : ""}`);
      }
      return;
    }
    const { view } = destination;
    const typing = document.activeElement === chatInput;
    layout.showView(view);
    const keepTyping = () => typing && chatInput.focus({ preventScroll: true });
    if (view === "collections") {
      await (destination.collection_id ? collectionPanel.open(destination.collection_id) : collectionPanel.load(null));
    } else if (view === "jobs") {
      await (destination.job ? jobPanel.open(destination.job) : jobPanel.load("", destination.state ?? ""));
    } else if (view === "library") {
      await (destination.document ? libraryPanel.open(destination.document, true) : libraryPanel.load());
      const kind = destination.picture ? "picture" : destination.table ? "table" : null;
      // Only if the document is there: the user can have opened another one while it loaded.
      if (kind && libraryPanel.screen()?.document === destination.document) {
        const opening = libraryPanel.openPart(kind, destination[kind]);
        keepTyping();
        await opening;
      }
    } else if (view === "assets") {
      await (destination.asset ? assetPanel.open(destination.asset) : assetPanel.load());
    }
    keepTyping();
  }

  // Forms with something typed in them that is not saved.
  const typedIn = new WeakSet();
  const isShown = (form) => form.isConnected && !form.closest("[hidden]");
  document.querySelector(".view-panel").addEventListener("input", ({ target }) => target.form && typedIn.add(target.form));
  for (const ended of ["reset", "submit"]) {
    // The settings stay on screen after they are saved. Other forms close, and one that could not be saved stays as it is.
    document.addEventListener(ended, ({ target }) => (ended === "reset" || settingsView.contains(target)) && typedIn.delete(target));
  }

  function isEditing(view) {
    return [layout.activeView, view].some((name) => {
      const element = document.getElementById(`${name}-view`);
      return (name === "assets" && assetPanel.unsaved)
        || [...element.querySelectorAll("form")].some((form) => isShown(form) && (typedIn.has(form)
          || (form.contains(document.activeElement) && document.activeElement.matches("input, textarea, select"))));
    });
  }

  const leftView = createNavigator({ active: () => active, isEditing, open: openDestination, screen: whatIsOnScreen });
  // A click in a view opens, closes or changes something there. Turning the globe does not.
  document.querySelector(".view-panel").addEventListener("click", ({ target }) => {
    if (!target.closest("#globe-view")) {
      leftView.moved();
    }
  }, true);

  async function navigate(session, destination, question) {
    const result = await leftView.go({ session, destination, ...question });
    if (result.outcome === "deferred") {
      session.offer(`Open ${destinationName(destination)}`, () => openDestination(destination, true));
    } else if (result.outcome === "failed") {
      session.addMessage(`Could not open ${destinationName(destination)}.${result.reason ? ` ${result.reason}` : ""}`);
    }
    return result;
  }

  // In its newest version, whichever the reference names; with exact, in that one.
  function openDocument(reference, { exact = false } = {}) {
    leftView.moved();
    layout.showView("library");
    libraryPanel.open(reference, exact).catch(showError);
  }

  // Opens a table, with a chart of it above, if there is one.
  function openTable(reference, chart = null) {
    leftView.moved();
    layout.showView("assets");
    assetPanel.open(reference, chart).catch(showError);
  }

  // Puts a saved dataset on the map of a session, which is then linked to it. The selection chooses some rows.
  async function showRows(session, reference, selection) {
    const markers = await call("assetMarkers", [reference], selection ?? undefined);
    if (session !== active) {
      return;
    }
    session.record({
      type: "markers", keep: false, assets: markers.assets, ...(selection ? { selection } : {}),
      sets: markers.sets.map(({ title: name, source, found }) => ({ title: name, source, found })),
    });
    session.changeMap({ markers });
  }

  // A table that a background task made, when somebody asks to see it.
  function showTable(reference) {
    leftView.moved();
    layout.showView("globe");
    showRows(active, reference).catch(showError);
  }

  // The places of a picture of a document, when somebody asks to see them in the Library.
  async function showPicturePlaces(reference, number) {
    const session = active;
    const { shapes } = await call("picturePlaces", reference, number);
    if (session !== active) {
      return;
    }
    leftView.moved();
    layout.showView("globe");
    session.record({ type: "shapes", ...shapes });
    session.changeMap({ shapes });
  }

  // A bar of a chart in the chat was clicked: the globe shows its rows, or all rows again.
  function showChartRows(session, chart, selection, view) {
    leftView.moved();
    layout.showView("globe");
    showRows(session, chart.asset, selection).catch((error) => {
      view.clearSelection();
      showError(error);
    });
  }

  const assetPanel = createAssetPanel({
    element: assetsView,
    call,
    onOpenCollection: (collection) => openCollection(collection.id),
    onOpenSession: ({ id, file, summary }) => openSession({ id: id ?? file, file, title: summary }).catch(showError),
  });
  const libraryPanel = createLibraryPanel({
    element: libraryView,
    call,
    onOpenCollection: (collection) => openCollection(collection.id),
    onOpenTable: (reference) => openTable(reference),
    onShowPlaces: (reference, number) => showPicturePlaces(reference, number).catch(showError),
    onOpenSession: ({ id, file, summary }) => openSession({ id: id ?? file, file, title: summary }).catch(showError),
    onAddFiles: (request) => addToLibrary(request).catch(showError),
  });
  // What is open left of the chat, taken once for each question, so that the model knows what "this document"
  // means (screen-context.js). Each view reports from its own panel.
  const screenNow = screenContext.createScreen({
    activeView: () => layout.activeView,
    providers: {
      library: () => libraryPanel.screen(),
      assets: () => assetPanel.screen(),
      collections: () => collectionPanel.screen(),
      jobs: () => jobPanel.screen(),
      sessions: () => sessionPanel.screen(active?.id),
      globe: () => screenContext.globeScreen(active?.map, results.selected),
      models: () => panel.screen(),
      services: () => servicePanel.screen(),
      tools: () => toolPanel.screen(),
      agents: () => agentPanel.screen(),
      settings: () => settingsPanel.screen(),
      diagnostics: () => ({ mode: "log", status: "ready" }),
    },
  });
  function whatIsOnScreen() {
    return screenNow();
  }

  function showLibrary() {
    leftView.moved();
    layout.showView("library");
    libraryPanel.load().catch(showError);
  }

  // A job or a delete changed the library: the Library view shows it, if it is open.
  function refreshLibrary() {
    if (!libraryView.classList.contains("hidden-view")) {
      libraryPanel.refresh().catch(showError);
    }
  }

  function showJob(number) {
    leftView.moved();
    layout.showView("jobs");
    jobPanel.open(number).catch(showError);
  }

  // The cards of each job, to follow it again when it goes on.
  const jobCards = new Map();

  function showJobCard(conversation, bubble, number, restored = false) {
    const card = createJobCard({
      bubble, call, number, restored,
      record: (entry) => conversation.record(entry),
      onShow: showJob,
      onOpen: (reference, kind) => (kind === "table" ? openTable : openDocument)(reference),
      onGlobe: showTable,
      onLibrary: showLibrary,
      onEnd: refreshLibrary,
    });
    jobCards.set(number, [...(jobCards.get(number) ?? []), card]);
  }

  function followJob(job) {
    if (job.state === "running") {
      jobCards.get(job.number)?.forEach((card) => card.follow());
    }
  }

  // Files and folders for the library, from /library add, Add files… or a drop. The job follows in the chat.
  async function addToLibrary(request) {
    const conversation = active;
    const { job } = await call("addFiles", { ...request, session: conversation.id });
    // Adding files changes the library, so the session gets its file, with the documents that the job adds.
    conversation.started = true;
    showJobCard(conversation, conversation.addBubble("", "bot"), job);
  }

  // /library reconvert: a job that waits for Start, with its card in the chat.
  async function reconvert(text) {
    const conversation = active;
    const { job } = await call("reconvert", { ...documentRequest(text, true), session: conversation.id });
    conversation.started = true;
    showJobCard(conversation, conversation.addBubble("", "bot"), job);
  }

  // /library delete: what would move to the trash, and a confirmation in the chat.
  async function deleteDocuments(text) {
    const request = documentRequest(text);
    const { documents } = await call("deleteDocuments", { ...request, check: true });
    const lines = documents.map((item) => {
      const what = item.all ? `${item.versions.length === 1 ? "1 version" : `all ${item.versions.length} versions`}`
        : `version ${item.versions.join(", ")}`;
      const used = item.sessions.length
        ? ` Used in ${item.sessions.length === 1 ? "1 session" : `${item.sessions.length} sessions`}: ${item.sessions.map((session) => `“${session.summary ?? session.started}”`).join(", ")}.` : "";
      const collections = item.collections.length
        ? ` In ${item.collections.length === 1 ? "1 collection" : `${item.collections.length} collections`}: ${item.collections.map(({ name }) => `“${name}”`).join(", ")}.` : "";
      const busy = item.busy ? ` Job ${item.busy} uses it now.` : "";
      return `“${item.title}” (${item.id.slice(0, 8)}), ${what}, ${formatSize(item.bytes)}.${used}${collections}${busy}`;
    });
    const busy = documents.find((item) => item.busy)?.busy;
    if (busy) {
      // The backend refuses it: say what to do first.
      active.addMessage([...lines, `Wait for job ${busy}, or end it with /jobs stop ${busy.slice(1)} or /jobs cancel ${busy.slice(1)}, and delete then.`].join("\n"));
      return;
    }
    const bubble = active.addBubble(["Move to the trash:", ...lines, "The files on your disk stay as they are."].join("\n"), "bot");
    const keep = document.createElement("button");
    keep.type = "button";
    keep.className = "text-button";
    keep.textContent = "Cancel";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "text-button danger";
    remove.textContent = "Move to the trash";
    const actions = document.createElement("p");
    actions.append(remove, " ", keep);
    bubble.append(actions);
    keep.addEventListener("click", () => actions.replaceChildren("Nothing was moved."));
    remove.addEventListener("click", async () => {
      remove.disabled = true;
      try {
        // Only the versions that it showed: a version saved since then stays.
        const expected = Object.fromEntries(documents.map((item) => [item.id, item.versions]));
        const { moved } = await call("deleteDocuments", { ...request, expected });
        actions.replaceChildren(`Moved ${moved === 1 ? "1 version" : `${moved} versions`} to the trash.`);
        refreshLibrary();
      } catch (error) {
        remove.disabled = false;
        actions.append(` ${error.message}`);
      }
    });
  }

  // "12", "#12", a UUID, or its first 8 characters: the number of the job, from the backend for a UUID.
  async function jobNumber(text) {
    const wanted = text.trim();
    const match = /^#?(\d{1,7})$/.exec(wanted);
    if (match) {
      return Number(match[1]);
    }
    if (!/^[0-9a-f]{8}[0-9a-f-]{0,28}$/i.test(wanted)) {
      throw new Error("Give the number of a job, such as 12, or its UUID, or its first 8 characters.");
    }
    return (await call("job", wanted)).number;
  }

  // A change from the chat: Start needs the revision of the overview, so the view shows it first. A job that sends
  // documents to a model starts only when that overview was on screen, and its Retry only from its button.
  async function changeJob(action, text) {
    const number = await jobNumber(text);
    const job = await call("job", number);
    if (action === "start" && job.look_first && job.state === "waiting_for_start" && !sawOverview(job)) {
      showJob(number);
      addMessage(`The overview of job #${number} is open: it says what is read, and by which model. Start it there, or type /jobs start ${number} again.`);
      return;
    }
    if (action === "retry" && job.retry) {
      showJob(number);
      addMessage(`Job #${number} is open: ${retryLabel(job.retry)}. Click it there.`);
      return;
    }
    const changed = await call("changeJob", action, number, job.revision);
    followJob(changed);
    addMessage(jobLine(changed));
    if (!jobsView.classList.contains("hidden-view")) {
      await jobPanel.open(number);
    }
  }

  const collectionPanel = createCollectionPanel({
    element: collectionsView,
    call,
    onOpenDocument: openDocument,
    onOpenTable: (reference) => openTable(reference),
    onShowLibrary: (collection) => {
      layout.showView("library");
      libraryPanel.load(collection).catch(showError);
    },
    onShowAssets: (collection) => {
      layout.showView("assets");
      assetPanel.load(collection).catch(showError);
    },
  });

  function openCollection(wanted) {
    leftView.moved();
    layout.showView("collections");
    return collectionPanel.open(wanted).catch(showError);
  }

  // /collections …: a change from the chat answers in the chat, and the view shows the collection.
  async function changeCollection(subcommand, text) {
    const request = collectionRequest(subcommand, text);
    const body = { action: subcommand, collection: request.name };
    if (subcommand === "new") {
      Object.assign(body, { collection: undefined, name: request.name });
    } else if (subcommand === "rename") {
      body.name = request.words.join(" ");
    } else if (subcommand === "describe") {
      Object.assign(body, { description: request.description, topics: request.topics });
    } else if (subcommand === "add" || subcommand === "remove") {
      body.ids = request.words;
    }
    const changed = await call("changeCollection", body);
    const done = {
      new: `Made the collection “${changed.name}”.`,
      add: `“${changed.name}” now has ${collectionLine(changed)}.`,
      remove: `“${changed.name}” now has ${collectionLine(changed)}.`,
      describe: `Saved the description of “${changed.name}”, version ${changed.description_version}.`,
      rename: `The collection is now called “${changed.name}”.`,
    }[subcommand];
    addMessage(done);
    await openCollection(changed.id);
  }

  // /collections delete asks first, in the chat.
  async function deleteCollection(text) {
    const { name } = collectionRequest("delete", text);
    const { collection } = await call("collectionMembers", name, null);
    const bubble = active.addBubble(`Move the collection “${collection.name}” (${collectionLine(collection)}) to the trash? `
      + "Its documents and tables stay in the library.", "bot");
    const keep = document.createElement("button");
    keep.type = "button";
    keep.className = "text-button";
    keep.textContent = "Keep";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "text-button danger";
    remove.textContent = "Move to trash";
    const actions = document.createElement("p");
    actions.append(keep, " ", remove);
    bubble.append(actions);
    keep.addEventListener("click", () => {
      actions.replaceChildren("Kept.");
    });
    remove.addEventListener("click", async () => {
      remove.disabled = true;
      try {
        await call("changeCollection", { action: "delete", collection: collection.id });
        actions.replaceChildren("Moved to the trash. You can restore it from the trash of its description document.");
        if (!collectionsView.classList.contains("hidden-view")) {
          await collectionPanel.load();
        }
      } catch (error) {
        actions.replaceChildren(error.message);
      }
    });
  }

  const jobPanel = createJobPanel({
    element: jobsView,
    call,
    // A done item of a library job opens its document.
    onOpenItem: (item) => openDocument(item.asset),
    onOpenDocument: openDocument,
    onOpenTable: (reference) => openTable(reference),
    onShowTable: showTable,
    // Titles, metadata or tables changed.
    onDecided: refreshLibrary,
    onChange: followJob,
  });
  const panel = createModelPanel({
    element: modelsView,
    call,
    onUse: (name) => useModel(name).catch(showError),
    onChange: ({ active }) => {
      setActiveModel(active);
      prepareSoon(true);
    },
  });

  // All sessions use the same model. Answers in other sessions finish with the model they started with.
  async function useModel(name) {
    active.stop();
    await call("useModel", name);
    setActiveModel(name);
    panel.setActive(name);
    agentPanel.refresh().catch((error) => debug(error.message, "error"));
    if (!name) {
      addMessage("No chat model. Plain text searches for places.");
      return;
    }
    const { known, modes } = panel.choices().find((item) => item.name === name) ?? {};
    addMessage(`Now chatting with ${name}.${known && !modes.includes("Tools")
      ? " It doesn't support tools, so it can't search or use the globe." : ""}`);
    prepareSoon(true);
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
      } else if (active) {
        prepareSoon(true);
      }
    } catch (error) {
      addMessage(`Could not load the models. ${error.message}`);
    }
  }

  // Asks the agent of the session, or the one that is named. Before earlier questions go to a server that they were
  // not answered at, the user decides.
  async function ask(text, agent = active.agent) {
    clearTimeout(prepareTimer);
    const session = active;
    const screen = whatIsOnScreen();
    const { moves } = leftView;
    session.stop();
    const isWanted = session.beginSearch();
    const to = await call("chatDestination", agent, activeModel, session.destinations());
    if (!isWanted()) {
      return;
    }
    const send = () => session.ask(text, to.model, preparing === to.model, { agent, destination: to.destination, screen, moves });
    if (to.elsewhere && !session.forward.has(to.destination)) {
      session.askToForward(to, send);
      return;
    }
    await send();
  }

  const actions = {
    go: goTo,
    zoom,
    home() {
      layout.showView("globe");
      stopFlight();
      viewer.camera.flyTo({ destination: homePosition, duration: 2.0 });
    },
    clear() {
      active.changeMap({ clear: true });
      active.record({ type: "clear" });
    },
    results() {
      layout.showView("globe");
      if (!results.toggle()) {
        addMessage("There are no results yet. With a chat model, try “show the airports in Switzerland”.");
      }
    },
    globe() {
      layout.showView("globe");
    },
    model: changeModels,
    agents: changeAgents,
    async services() {
      loadVlmPresets();
      layout.showView("services");
      await servicePanel.load();
    },
    async tools() {
      layout.showView("tools");
      await toolPanel.load();
    },
    async settings() {
      layout.showView("settings");
      await settingsPanel.load();
    },
    async assets() {
      layout.showView("assets");
      await assetPanel.load();
    },
    library: {
      async list(text) {
        const filters = listRequest(text ?? "");
        layout.showView("library");
        await libraryPanel.load(null, filters);
      },
      async jobs() {
        layout.showView("jobs");
        await jobPanel.load("library_add");
      },
      add: (text) => addToLibrary(libraryRequest(text)),
      delete: (text) => deleteDocuments(text),
      reconvert: (text) => reconvert(text),
    },
    collections: {
      async list(topic) {
        layout.showView("collections");
        await collectionPanel.load(topic || null);
      },
      new: (text) => changeCollection("new", text),
      show: (text) => openCollection(collectionRequest("show", text).name),
      add: (text) => changeCollection("add", text),
      remove: (text) => changeCollection("remove", text),
      describe: (text) => changeCollection("describe", text),
      rename: (text) => changeCollection("rename", text),
      delete: (text) => deleteCollection(text),
    },
    jobs: {
      async list() {
        layout.showView("jobs");
        await jobPanel.load();
      },
      async show(text) {
        layout.showView("jobs");
        await jobPanel.open(await jobNumber(text));
      },
      start: (text) => changeJob("start", text),
      cancel: (text) => changeJob("cancel", text),
      stop: (text) => changeJob("stop", text),
      resume: (text) => changeJob("resume", text),
      retry: (text) => changeJob("retry", text),
    },
    // A command with subcommands has one action for each.
    sessions: {
      async list() {
        layout.showView("sessions");
        await sessionPanel.load();
      },
      new: () => newSession(),
      async switch(wanted) {
        if (!wanted) {
          await sessionMenu.open();
          return;
        }
        const found = await sessionMenu.find(wanted);
        if (found) {
          await openSession(found);
        } else {
          active.addMessage(`No other session matches '${wanted}'. Type /sessions to see them all.`);
        }
      },
    },
    diagnostics() {
      layout.showView("diagnostics");
    },
    help(topic) {
      addMessage(helpText(topic));
    },
    async bye() {
      active.stop();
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
    const matches = suggestCommands(chatInput.value, vlmPresets);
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

  // Fills in a suggestion. After a command with subcommands, they appear at once.
  function complete(command) {
    chatInput.value = command.text;
    fitInput();
    selected = 0;
    navigated = false;
    renderSuggestions();
    chatInput.focus();
  }

  // The message box grows with what is typed, so that a long message wraps instead of scrolling sideways.
  function fitInput() {
    chatInput.style.height = "auto";
    chatInput.style.height = `${chatInput.scrollHeight + chatInput.offsetHeight - chatInput.clientHeight}px`;
  }

  chatInput.addEventListener("input", () => {
    fitInput();
    selected = 0;
    navigated = false;
    renderSuggestions();
  });
  chatInput.addEventListener("blur", hideSuggestions);
  chatInput.addEventListener("keydown", (event) => {
    if (event.isComposing) {
      return;
    }
    const matches = suggestions.hidden ? [] : suggestCommands(chatInput.value, vlmPresets);
    if (event.key === "Enter" && !event.shiftKey) {
      // Enter completes a chosen or partly typed command; otherwise it sends the message, as in a one-line box.
      // Shift+Enter starts a new line.
      event.preventDefault();
      if (matches.length && (navigated || !parseInput(chatInput.value)?.name)) {
        complete(matches[selected]);
      } else {
        chatForm.requestSubmit();
      }
      return;
    }
    if (suggestions.hidden) {
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      navigated = true;
      selected = (selected + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length;
      renderSuggestions();
    } else if (event.key === "Tab" && !event.shiftKey) {
      event.preventDefault();
      complete(matches[selected]);
    } else if (event.key === "Escape") {
      hideSuggestions();
    }
  });

  // Files and folders dropped on the message box: their paths are typed where the cursor is, as in a terminal.
  const hasFiles = (event) => [...(event.dataTransfer?.types ?? [])].includes("Files");
  chatInput.addEventListener("dragover", (event) => {
    if (hasFiles(event) && !chatInput.disabled) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      chatInput.classList.add("dropping");
    }
  });
  chatInput.addEventListener("dragleave", () => chatInput.classList.remove("dropping"));
  chatInput.addEventListener("drop", (event) => {
    chatInput.classList.remove("dropping");
    if (!hasFiles(event) || chatInput.disabled) {
      return;
    }
    event.preventDefault();
    const paths = [...event.dataTransfer.files].map((file) => window.earthExplorer?.pathForFile(file)).filter(Boolean);
    if (!paths.length) {
      return;
    }
    const { value, selectionStart: start = value.length, selectionEnd: end = value.length } = chatInput;
    const before = value.slice(0, start);
    const after = value.slice(end);
    const text = `${before && !/\s$/.test(before) ? " " : ""}${paths.map(quotePath).join(" ")}${after && !/^\s/.test(after) ? " " : ""}`;
    chatInput.value = `${before}${text}${after}`;
    chatInput.focus();
    chatInput.setSelectionRange(start + text.length, start + text.length);
    chatInput.dispatchEvent(new Event("input"));
  });

  chatForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const raw = chatInput.value;
    const command = parseInput(raw);
    if (!command || chatInput.disabled) {
      return;
    }

    if (!active.started && command.name === "go") {
      // The first question or place gives the session its name, and its file.
      active.started = true;
      active.title = (command.plain ?? command.argument).replace(/\s+/g, " ").slice(0, 140);
    }
    // Switching is not part of the conversation.
    if (!(command.name === "sessions" && ["new", "switch"].includes(command.subcommand))) {
      addMessage(raw, "user");
    }
    chatInput.value = "";
    fitInput();
    hideSuggestions();
    if (["go", "zoom", "home", "clear"].includes(command.name)) {
      active.stop();
    }
    if (command.error) {
      addMessage(command.error);
      return;
    }
    if (command.plain && activeModel) {
      await ask(command.plain).catch(showError);
    } else {
      if (!["clear", "help"].includes(command.name)) {
        leftView.moved();
      }
      const action = command.subcommand ? actions[command.name][command.subcommand] : actions[command.name];
      await Promise.resolve(action(command.argument)).catch(showError);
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
  homeFolder = await call("homeFolder").catch(() => "");
  await newSession();
  // Commands work without the backend; place searches wait until it is ready.
  chatInput.disabled = false;
  status.textContent = STARTING_MESSAGE;
  // The way back of a detail, the same in every view (detail-view.js): ⌘[ or Alt+←, Escape outside a field, and the
  // back button of a mouse.
  const shownView = () => document.querySelector(".view.page:not(.hidden-view)");
  document.addEventListener("keydown", (event) => {
    const inField = event.target.closest?.("input, textarea, select, [contenteditable]");
    const backKey = ((event.metaKey || event.ctrlKey) && event.key === "[") || (event.altKey && event.key === "ArrowLeft")
      || (event.key === "Escape" && !inField && !document.querySelector(":popover-open"));
    if (backKey && !event.defaultPrevented && goBack(shownView())) {
      leftView.moved();
      event.preventDefault();
    }
  });
  document.addEventListener("mouseup", (event) => {
    if (event.button === 3 && goBack(shownView())) {
      leftView.moved();
      event.preventDefault();
    }
  });
  document.addEventListener("keydown", (event) => {
    const key = event.key.toLowerCase();
    if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && (key === "n" || key === "k")) {
      event.preventDefault();
      (key === "n" ? newSession() : sessionMenu.open()).catch(showError);
    }
  });
  try {
    const { error } = await window.earthExplorer.backendStatus();
    if (error) {
      status.textContent = error;
    } else if (status.textContent === STARTING_MESSAGE) {
      status.textContent = "";
    }
    if (!error) {
      await restoreModel();
      await agentPanel.refresh().catch(showError);
      // The first session was there before the agents were known.
      if (!active.started && active.agent !== agentPanel.standard()) {
        active.setAgent(agentPanel.standard());
        drawModelLabel();
      }
    }
  } catch (error) {
    status.textContent = `Could not connect to the geocoding service. ${error.message}`;
  }
}

boot().catch((error) => {
  debug(`Boot failed: ${error.message}`, "error");
  showFatal(`Startup failed: ${error.message}`);
});
