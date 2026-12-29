// The search results on the globe, and a list of them beside it. A few results are
// dots. Many results are hexagons from far away, and dots from close by.
function createResults({ element, viewer, Cesium, fly }) {
  // Checked to stay distinct for color-blind people on this map. Sets after these share a gray.
  const COLORS = ["#dc3c3d", "#1757ac", "#d28e05", "#00a888"];
  const OTHER_COLOR = "#6b6b6b";
  // Up to this many results are always dots.
  const MAX_PLAIN_DOTS = 300;
  const HEXAGON_PIXELS = 11;
  // Dots replace the hexagons when those hold fewer results than this on average.
  const MIN_PER_HEXAGON = 3;
  const MAX_HEXAGONS = 4_000;
  // With more names than this, a label only shows for the selected dot.
  const MAX_LABELS = 40;
  // A label needs this much room: it hides when the camera is farther away than
  // this many times the distance to the next label.
  const LABEL_ROOM = 6;
  const LIST_PAGE = 100;
  // Closer than this, dots are never cut off by the ground. Farther away, the Earth hides its far side.
  const ALWAYS_VISIBLE_DISTANCE = 2_000_000;
  const METERS_PER_DEGREE = 111_320;

  const { scene, camera } = viewer;
  const points = scene.primitives.add(new Cesium.PointPrimitiveCollection());
  const labels = scene.primitives.add(new Cesium.LabelCollection());
  const legend = create("div", "hexagon-legend");
  const selection = create("div", "result-selection");
  const tooltip = create("div", "map-tooltip");
  tooltip.hidden = true;
  viewer.container.append(tooltip);

  let sets = [];
  let total = 0;
  let selected = null;
  // The hexagons on screen: { radius, cells, steps, primitive }. Null while dots show.
  let hexagons = null;
  let drawnRadius = null;

  function create(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = text ?? "";
    return node;
  }

  function plural(count) {
    return `${count.toLocaleString()} ${count === 1 ? "result" : "results"}`;
  }

  // Only these pages can be opened. Tables from the chat can have any link, or none.
  function sourceLink(item) {
    if (!/^https:\/\/www\.(?:openstreetmap|wikidata)\.org\//.test(item.url ?? "")) {
      return "";
    }
    const link = create("a", "result-link", "Source");
    link.href = item.url;
    link.target = "_blank";
    link.setAttribute("aria-label", `Source for ${item.title}`);
    return link;
  }

  function away({ distance }) {
    return typeof distance === "number" ? `${distance.toLocaleString("en", { maximumFractionDigits: 1 })} km` : null;
  }

  function coordinates({ lat, lon }) {
    return `${lat.toFixed(3)}, ${lon.toFixed(3)}`;
  }

  // Dots

  function dotSize() {
    return total > MAX_PLAIN_DOTS ? 7 : 10;
  }

  function addLabel(item) {
    item.label ??= labels.add({
      id: item,
      position: item.position,
      text: item.title,
      // Drawn at twice the size, so that it stays sharp.
      font: "26px sans-serif",
      scale: 0.5,
      style: Cesium.LabelStyle.FILL_AND_OUTLINE,
      outlineColor: Cesium.Color.fromCssColorString("#05070d"),
      outlineWidth: 6,
      horizontalOrigin: Cesium.HorizontalOrigin.CENTER,
      pixelOffset: new Cesium.Cartesian2(0, -18),
      disableDepthTestDistance: ALWAYS_VISIBLE_DISTANCE,
    });
  }

  function deselect() {
    if (!selected) {
      return;
    }
    selected.point.pixelSize = dotSize();
    selected.row?.classList.remove("selected");
    if (selected.labeled) {
      selected.label.distanceDisplayCondition = selected.condition;
    } else {
      labels.remove(selected.label);
      selected.label = null;
    }
    selected = null;
    selection.replaceChildren();
  }

  function select(item) {
    deselect();
    selected = item;
    item.point.pixelSize = 16;
    addLabel(item);
    item.label.distanceDisplayCondition = undefined;
    // With many results, the dot is often not in the visible part of the list.
    selection.append(
      create("strong", "", item.title), create("span", "result-detail", [coordinates(item), away(item)].filter(Boolean).join(" · ")), sourceLink(item)
    );
    item.row?.classList.add("selected");
  }

  function flyTo(position, range) {
    fly(new Cesium.BoundingSphere(position, 1), { range });
  }

  function addDots() {
    points.removeAll();
    labels.removeAll();
    const named = sets.flatMap(({ located }) => located.filter(({ name }) => name));
    const labeled = named.length <= MAX_LABELS ? new Set(named) : new Set();
    const placed = [];
    for (const { located, color } of sets) {
      const fill = Cesium.Color.fromCssColorString(color);
      for (const item of located) {
        item.point = points.add({
          id: item,
          position: item.position,
          color: fill,
          pixelSize: dotSize(),
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: total > MAX_PLAIN_DOTS ? 1 : 1.5,
          disableDepthTestDistance: ALWAYS_VISIBLE_DISTANCE,
        });
        item.label = null;
        item.labeled = labeled.has(item);
        if (item.labeled) {
          const room = Math.min(...placed.map((other) => Cesium.Cartesian3.distance(item.position, other)));
          item.condition = Number.isFinite(room)
            ? new Cesium.DistanceDisplayCondition(0, Math.max(room * LABEL_ROOM, 1))
            : undefined;
          addLabel(item);
          item.label.distanceDisplayCondition = item.condition;
          placed.push(item.position);
        }
      }
    }
  }

  // Hexagons

  // From light to dark. The middle step is the color of the set.
  function stepColor(color, step, steps) {
    const position = steps > 1 ? step / (steps - 1) : 0.5;
    const base = Cesium.Color.fromCssColorString(color);
    const target = position < 0.5 ? Cesium.Color.WHITE : Cesium.Color.BLACK;
    const amount = position < 0.5 ? (0.5 - position) * 0.8 : (position - 0.5) * 1.3;
    return Cesium.Color.lerp(base, target, amount, new Cesium.Color());
  }

  function stepOf(count, steps) {
    return steps.findLastIndex((start) => count >= start);
  }

  function mainSet({ counts }) {
    return sets[counts.indexOf(Math.max(...counts))];
  }

  // The size that fills about the same number of pixels from any distance.
  // It changes in steps of two, so that the hexagons stay put while the camera moves a little.
  function wantedRadius() {
    const { clientWidth, clientHeight } = scene.canvas;
    const middle = camera.pickEllipsoid(new Cesium.Cartesian2(clientWidth / 2, clientHeight / 2));
    const { height, latitude } = camera.positionCartographic;
    const distance = middle ? Cesium.Cartesian3.distance(camera.positionWC, middle) : height;
    const center = middle ? Cesium.Cartographic.fromCartesian(middle).latitude : latitude;
    const metersPerPixel = (2 * distance * Math.tan(camera.frustum.fovy / 2)) / clientHeight;
    const degrees = (HEXAGON_PIXELS * metersPerPixel) / METERS_PER_DEGREE / Math.max(0.1, Math.cos(center));
    return 2 ** Math.round(Math.log2(degrees));
  }

  function drawHexagons({ cells, radius, steps }) {
    const positions = new Float64Array(cells.size * 7 * 3);
    const colors = new Uint8Array(cells.size * 7 * 4);
    const indices = new Uint32Array(cells.size * 6 * 3);
    let cellIndex = 0;
    for (const cell of cells.values()) {
      const first = cellIndex * 7;
      const color = stepColor(mainSet(cell).color, stepOf(cell.total, steps), steps.length).withAlpha(0.88).toBytes();
      hexagonOutline(cell.position, radius, 0.93).forEach(([lon, lat], corner) => {
        const { x, y, z } = Cesium.Cartesian3.fromDegrees(lon, lat);
        positions.set([x, y, z], (first + corner) * 3);
        colors.set(color, (first + corner) * 4);
      });
      for (let corner = 0; corner < 6; corner += 1) {
        indices.set([first, first + corner + 1, first + ((corner + 1) % 6) + 1], (cellIndex * 6 + corner) * 3);
      }
      cellIndex += 1;
    }
    const geometry = new Cesium.Geometry({
      attributes: {
        position: new Cesium.GeometryAttribute({
          componentDatatype: Cesium.ComponentDatatype.DOUBLE, componentsPerAttribute: 3, values: positions,
        }),
        color: new Cesium.GeometryAttribute({
          componentDatatype: Cesium.ComponentDatatype.UNSIGNED_BYTE, componentsPerAttribute: 4, normalize: true, values: colors,
        }),
      },
      indices,
      primitiveType: Cesium.PrimitiveType.TRIANGLES,
      boundingSphere: Cesium.BoundingSphere.fromVertices(positions),
    });
    return scene.primitives.add(new Cesium.Primitive({
      geometryInstances: new Cesium.GeometryInstance({ geometry }),
      appearance: new Cesium.PerInstanceColorAppearance({ flat: true, translucent: true }),
      asynchronous: false,
    }), 0);
  }

  function removeHexagons() {
    if (hexagons) {
      scene.primitives.remove(hexagons.primitive);
      hexagons = null;
    }
    legend.replaceChildren();
  }

  function drawLegend({ steps, cells }) {
    const max = Math.max(...[...cells.values()].map((cell) => cell.total));
    const scale = create("div", "legend-steps");
    const color = sets.length === 1 ? sets[0].color : OTHER_COLOR;
    steps.forEach((start, index) => {
      const end = (steps[index + 1] ?? max + 1) - 1;
      const step = create("span", "legend-step", end > start ? `${start.toLocaleString()}–${end.toLocaleString()}` : start.toLocaleString());
      step.style.borderTopColor = stepColor(color, index, steps.length).toCssColorString();
      scale.append(step);
    });
    legend.replaceChildren(create("p", "result-detail", "Results per hexagon"), scale);
    if (sets.length > 1) {
      legend.append(create("p", "result-detail", "Each hexagon has the color of its largest group."));
    }
    legend.append(create("p", "result-detail", "Zoom in, or click a hexagon, to see single results."));
  }

  // Chooses between dots and hexagons, and redraws when the hexagon size changes.
  function update() {
    if (total <= MAX_PLAIN_DOTS) {
      return;
    }
    const radius = wantedRadius();
    if (radius === drawnRadius) {
      return;
    }
    drawnRadius = radius;
    removeHexagons();
    tooltip.hidden = true;
    const cells = countHexagons(sets.map(({ located }) => located), radius);
    const dots = cells.size > Math.min(MAX_HEXAGONS, total / MIN_PER_HEXAGON);
    if (!dots) {
      const steps = countSteps(Math.max(...[...cells.values()].map((cell) => cell.total)));
      hexagons = { cells, radius, steps };
      hexagons.primitive = drawHexagons(hexagons);
      drawLegend(hexagons);
      deselect();
    }
    points.show = dots;
    labels.show = dots;
  }

  scene.preRender.addEventListener(update);

  // Mouse

  function hexagonUnder(position) {
    const ground = hexagons && camera.pickEllipsoid(position);
    if (!ground) {
      return null;
    }
    const { longitude, latitude } = Cesium.Cartographic.fromCartesian(ground);
    const key = hexagonAt(Cesium.Math.toDegrees(longitude), Cesium.Math.toDegrees(latitude), hexagons.radius).join();
    return hexagons.cells.get(key) ?? null;
  }

  function itemUnder(position) {
    const item = scene.pick(position, 7, 7)?.id;
    return item?.point ? item : null;
  }

  const { screenSpaceEventHandler: mouse } = viewer;
  mouse.setInputAction(({ position }) => {
    const cell = hexagonUnder(position);
    const item = cell ? null : itemUnder(position);
    if (cell) {
      const [[lon, lat]] = hexagonOutline(cell.position, hexagons.radius);
      flyTo(Cesium.Cartesian3.fromDegrees(lon, lat), hexagons.radius * METERS_PER_DEGREE * 12);
    } else if (item) {
      select(item);
      item.row?.scrollIntoView({ block: "nearest" });
    } else {
      deselect();
    }
  }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

  mouse.setInputAction(({ endPosition }) => {
    if (!total) {
      return;
    }
    const cell = hexagonUnder(endPosition);
    const item = cell ? null : itemUnder(endPosition);
    if (cell) {
      const lines = sets.length > 1
        ? sets.flatMap(({ title }, index) => (cell.counts[index] ? `${title}: ${cell.counts[index].toLocaleString()}` : []))
        : [plural(cell.total)];
      tooltip.textContent = lines.join("\n");
    } else if (item) {
      tooltip.textContent = `${item.title}\n${coordinates(item)}`;
    }
    tooltip.hidden = !cell && !item;
    const left = endPosition.x > scene.canvas.clientWidth - 240;
    tooltip.style.transform = `translate(${left ? "calc(-100% - 12px)" : "14px"}, 14px)`;
    tooltip.style.left = `${endPosition.x}px`;
    tooltip.style.top = `${endPosition.y}px`;
  }, Cesium.ScreenSpaceEventType.MOUSE_MOVE);

  viewer.container.addEventListener("mouseleave", () => {
    tooltip.hidden = true;
  });

  // List

  function drawRow(item) {
    const row = create("li", "result");
    const choose = create("button", "result-name", item.title);
    choose.type = "button";
    choose.disabled = !item.position;
    row.append(choose);
    if (!item.position) {
      row.append(create("span", "result-detail", "No location"));
    } else {
      if (!item.name) {
        choose.append(create("span", "result-detail", ` ${coordinates(item)}`));
      }
      choose.addEventListener("click", () => {
        select(item);
        flyTo(item.position, 12_000);
      });
    }
    if (away(item)) {
      row.append(create("span", "result-detail", away(item)));
    }
    row.append(sourceLink(item));
    item.row = row;
    return row;
  }

  function drawAreas(areas) {
    const details = create("details", "result-areas");
    details.open = areas.length <= 25;
    const list = create("ol", "");
    const most = Math.max(...areas.map(({ found }) => found));
    list.append(...[...areas].sort((a, b) => b.found - a.found).map(({ name, found }) => {
      const row = create("li", "result-area");
      const bar = create("span", "area-bar");
      bar.style.width = `${(found / Math.max(most, 1)) * 100}%`;
      row.append(create("span", "", name), create("span", "area-count", found.toLocaleString()), bar);
      return row;
    }));
    details.append(create("summary", "result-detail", `${areas.length} areas`), list);
    return details;
  }

  function addSet({ title, source, found, items, areas }) {
    const color = COLORS[sets.length] ?? OTHER_COLOR;
    const all = items.map(({ name, lat, lon, url, distance_km: distance }) => ({
      name, lat, lon, url, distance,
      title: name ?? "Unnamed",
      position: lat !== null && lon !== null ? Cesium.Cartesian3.fromDegrees(lon, lat) : null,
    }));
    const named = all.filter(({ name }) => name).sort((a, b) => a.name.localeCompare(b.name));
    // Results with a distance start with the nearest.
    const sorted = all.some(({ distance }) => typeof distance === "number")
      ? [...all].sort((a, b) => (a.distance ?? Infinity) - (b.distance ?? Infinity))
      : [...named, ...all.filter(({ name }) => !name)];

    const section = create("section", "result-set");
    const heading = create("h3", "");
    const dot = create("span", "result-dot");
    dot.style.background = color;
    heading.append(dot, title);
    const loaded = items.length < found ? `, ${items.length.toLocaleString()} loaded` : "";
    section.append(
      heading,
      create("p", "result-detail", source ? `${found.toLocaleString()} found in ${source}${loaded}. May be incomplete.` : `${found.toLocaleString()} rows in this table.`)
    );
    if (areas?.length > 1) {
      section.append(drawAreas(areas));
    }

    // Draw the rows in pages, because there can be tens of thousands.
    const list = create("ol", "");
    const more = create("button", "result-more");
    more.type = "button";
    let drawn = 0;
    const drawMore = () => {
      list.append(...sorted.slice(drawn, drawn + LIST_PAGE).map(drawRow));
      drawn = Math.min(drawn + LIST_PAGE, sorted.length);
      more.hidden = drawn === sorted.length;
      more.textContent = `Show more (${(sorted.length - drawn).toLocaleString()} left)`;
    };
    more.addEventListener("click", drawMore);
    drawMore();
    section.append(list, more);
    element.append(section);
    sets.push({ title, color, located: all.filter(({ position }) => position) });
  }

  return {
    // Returns the [longitude, latitude] of every result.
    show(newSets, keep) {
      if (!keep) {
        this.clear();
      }
      deselect();
      if (!sets.length) {
        element.append(selection, legend);
      }
      newSets.forEach(addSet);
      total = sets.reduce((sum, { located }) => sum + located.length, 0);
      addDots();
      removeHexagons();
      drawnRadius = null;
      points.show = true;
      labels.show = true;
      element.hidden = false;
      return sets.flatMap(({ located }) => located.map(({ lon, lat }) => [lon, lat]));
    },
    clear() {
      deselect();
      removeHexagons();
      sets = [];
      total = 0;
      drawnRadius = null;
      points.removeAll();
      labels.removeAll();
      tooltip.hidden = true;
      element.replaceChildren();
      element.hidden = true;
    },
    // Shows or hides the list. Returns false if there are no results.
    toggle() {
      if (sets.length) {
        element.hidden = !element.hidden;
      }
      return sets.length > 0;
    },
    get any() {
      return sets.length > 0;
    },
    // The result that is selected, for the chat (screen-context.js): its name and where it is, or null. Showing other
    // results or clearing the map deselects it.
    get selected() {
      return selected ? { name: selected.title, lat: selected.lat, lon: selected.lon } : null;
    },
  };
}
