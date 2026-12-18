// Draws the charts that make_chart calculated, as SVG. The backend has already counted and grouped the rows,
// so a chart has at most a few hundred marks, or 1,000 dots.
const { drawChart, formatValue, chartCaption, timeTicks, valueTicks } = (() => {
  const SVG = "http://www.w3.org/2000/svg";
  const HEIGHT = { small: 210, large: 360 };
  const BAR_ROW = 26;
  const BAR_THICKNESS = 16;
  const RADIUS = 4;
  const DAY = 86_400_000;
  const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

  function svg(tag, attributes = {}, ...children) {
    const node = document.createElementNS(SVG, tag);
    for (const [name, value] of Object.entries(attributes)) {
      node.setAttribute(name, value);
    }
    node.append(...children);
    return node;
  }

  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  function niceStep(rough) {
    if (!(rough > 0)) {
      return 1;
    }
    const power = 10 ** Math.floor(Math.log10(rough));
    return [1, 2, 2.5, 5, 10].map((step) => step * power).find((step) => step >= rough * 0.999);
  }

  // Round numbers for an axis from low to high, about this many.
  function valueTicks(low, high, count) {
    const top = high > low ? high : low + 1;
    const step = niceStep((top - low) / count);
    const ticks = [];
    for (let value = Math.ceil(low / step - 1e-9) * step; value <= top + step * 1e-9; value += step) {
      ticks.push(Number(value.toPrecision(12)));
    }
    return ticks;
  }

  // The axis starts and ends on a tick, and includes zero for counts and sums.
  function niceDomain(low, high, count, withZero) {
    const [from, to] = withZero ? [Math.min(0, low), Math.max(0, high)] : [low, high];
    const step = niceStep((to - from) / count || Math.abs(from) / count || 1);
    const start = Math.floor(from / step + 1e-9) * step;
    const end = Math.ceil(to / step - 1e-9) * step;
    return [start, end > start ? end : start + step];
  }

  const utc = (year, month = 0, day = 1) => Date.UTC(year, month, day);

  // Ticks on whole years, months or days, about this many.
  function timeTicks(low, high, count) {
    const start = new Date(low);
    const days = (high - low) / DAY;
    const ticks = [];
    if (days / 365.25 >= count / 2) {
      const step = Math.max(1, niceStep(days / 365.25 / count));
      for (let year = Math.ceil(start.getUTCFullYear() / step) * step; utc(year) <= high; year += step) {
        if (utc(year) >= low) ticks.push(utc(year));
      }
      return { ticks, unit: "year" };
    }
    if (days / 30.44 >= count / 2) {
      const step = [1, 2, 3, 6].find((months) => days / 30.44 / months <= count) ?? 12;
      let month = Math.ceil((start.getUTCFullYear() * 12 + start.getUTCMonth()) / step) * step;
      for (; utc(Math.floor(month / 12), month % 12) <= high; month += step) {
        if (utc(Math.floor(month / 12), month % 12) >= low) ticks.push(utc(Math.floor(month / 12), month % 12));
      }
      return { ticks, unit: "month" };
    }
    const step = [1, 2, 7, 14].find((size) => days / size <= count) ?? 28;
    for (let time = Math.ceil(low / DAY) * DAY; time <= high; time += step * DAY) {
      ticks.push(time);
    }
    return { ticks: ticks.length ? ticks : [low], unit: days < 2 ? "hour" : "day" };
  }

  function formatValue(value) {
    if (value === null || value === undefined) {
      return "no value";
    }
    if (typeof value !== "number") {
      return String(value);
    }
    const size = Math.abs(value);
    return size >= 10_000 ? compact.format(value)
      : value.toLocaleString("en", { maximumFractionDigits: size >= 100 ? 0 : size >= 1 ? 2 : 4 });
  }

  function formatTime(time, unit) {
    const options = {
      year: { year: "numeric" },
      quarter: { month: "short", year: "numeric" },
      month: { month: "short", year: "numeric" },
      hour: { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" },
    }[unit] ?? { day: "numeric", month: "short", year: "numeric" };
    return new Date(time).toLocaleString("en", { ...options, timeZone: "UTC" });
  }

  const count = (number, name, plural = `${name}s`) => `${number.toLocaleString("en")} ${number === 1 ? name : plural}`;

  // What the length of a bar or the height of a line means, such as "3 rows" or "mean of beds 120".
  function measured(chart, value) {
    return chart.y.name ? `${chart.y.aggregate} of ${chart.y.name}: ${formatValue(value)}` : count(value ?? 0, "row");
  }

  // How tall the plot will be, so that the chat can make room before it is drawn.
  function plotHeight(chart, size) {
    if (chart.type !== "bar") {
      return HEIGHT[size];
    }
    return ((chart.bars?.length ?? 0) + (chart.other && chart.other.value !== null ? 1 : 0)) * BAR_ROW + 8;
  }

  // Says how many rows the chart is about, and how many have no value, so that a gap is never hidden.
  function chartCaption(chart) {
    const { type, rows, used, x, y, where } = chart;
    const parts = [];
    const of = where ? `${count(rows, "row")} where ${where}` : count(rows, "row");
    if (type === "scatter") {
      parts.push(`${used.toLocaleString("en")} of ${of} have both values`);
      if (chart.points.length < used) {
        parts.push(`${chart.points.length.toLocaleString("en")} of them drawn, chosen at random`);
      }
      if (typeof chart.correlation === "number") {
        parts.push(`correlation ${chart.correlation.toFixed(2)}`);
      }
    } else if (used < rows) {
      const what = type === "bar" && !y.name ? `a value in ${x.name}` : type === "bar" ? `a number in ${y.name}` : `a value in ${x.name}`;
      parts.push(`${used.toLocaleString("en")} of ${of} have ${what}`);
    } else {
      parts.push(`All ${of}`);
    }
    if (type === "bar" && chart.other) {
      parts.push(`${count(chart.other.groups, "more group")}${chart.other.value === null ? " not shown" : ""}`);
    }
    if (type === "line" && chart.step) {
      parts.push(x.time ? `per ${chart.step}` : `in steps of ${chart.step}`);
    }
    return parts.join(" · ");
  }

  function linear([from, to], [start, end]) {
    const scale = (value) => start + ((value - from) / (to - from || 1)) * (end - start);
    return scale;
  }

  // A bar with rounded corners at its data end, and square at the baseline.
  function barPath(x0, x1, y0, y1, end) {
    const width = Math.abs(x1 - x0);
    const height = Math.abs(y1 - y0);
    const radius = Math.min(RADIUS, (end === "top" || end === "bottom" ? width : height) / 2,
      end === "top" || end === "bottom" ? height : width);
    const [left, right, top, bottom] = [Math.min(x0, x1), Math.max(x0, x1), Math.min(y0, y1), Math.max(y0, y1)];
    const r = Math.max(0, radius);
    if (end === "top") {
      return `M${left},${bottom}V${top + r}Q${left},${top} ${left + r},${top}H${right - r}Q${right},${top} ${right},${top + r}V${bottom}Z`;
    }
    if (end === "bottom") {
      return `M${left},${top}V${bottom - r}Q${left},${bottom} ${left + r},${bottom}H${right - r}Q${right},${bottom} ${right},${bottom - r}V${top}Z`;
    }
    if (end === "right") {
      return `M${left},${top}H${right - r}Q${right},${top} ${right},${top + r}V${bottom - r}Q${right},${bottom} ${right - r},${bottom}H${left}Z`;
    }
    return `M${right},${top}H${left + r}Q${left},${top} ${left},${top + r}V${bottom - r}Q${left},${bottom} ${left + r},${bottom}H${right}Z`;
  }

  // Draws the chart into the element, and again when its width changes.
  // onSelect gets the rows behind a bar, or null, if the chart can show its rows on the globe.
  function drawChart(element, chart, { size = "small", onSelect = null, onLarger = null } = {}) {
    const selectable = Boolean(onSelect && chart.mappable);
    const plot = create("div", "chart-plot");
    plot.style.minHeight = `${plotHeight(chart, size)}px`;
    const tip = create("div", "chart-tip");
    tip.hidden = true;
    tip.setAttribute("role", "status");
    const caption = create("p", "chart-note", chartCaption(chart));
    const heading = create("figcaption", "chart-title", chart.title);
    const figure = create("figure", `chart chart-${size}`, heading, caption, plot);
    const footer = create("p", "chart-note");
    if (selectable) {
      footer.append(`Click a ${chart.type === "bar" ? "bar" : "column"} to show its rows on the globe. `);
    }
    footer.append(`From “${chart.asset_title}”`);
    if (onLarger) {
      const larger = create("button", "text-button", "Open larger");
      larger.type = "button";
      larger.addEventListener("click", onLarger);
      footer.append(" · ", larger);
    }
    figure.append(footer);
    element.replaceChildren(figure);
    let selected = null;
    let width = 0;

    function showTip(lines, x, y) {
      tip.replaceChildren(...lines.map((line, index) => create(index ? "span" : "strong", "", line)));
      tip.hidden = false;
      const left = Math.min(Math.max(0, x + 12), Math.max(0, plot.clientWidth - tip.offsetWidth));
      tip.style.left = `${left}px`;
      tip.style.top = `${Math.max(0, y - tip.offsetHeight - 8)}px`;
    }

    function hideTip() {
      tip.hidden = true;
    }

    // A bar or column that shows its rows on the globe when it is clicked.
    function makeSelectable(target, key, selection, label, marks) {
      if (!selectable) {
        return;
      }
      target.setAttribute("tabindex", "0");
      target.setAttribute("role", "button");
      target.setAttribute("aria-label", `${label}. Show these rows on the globe`);
      target.setAttribute("aria-pressed", String(selected === key));
      target.classList.add("chart-target");
      const choose = () => {
        selected = selected === key ? null : key;
        draw(true);
        onSelect(selected === null ? null : { ...selection, where: chart.where ?? undefined });
        plot.querySelector(`[data-key="${CSS.escape(String(key))}"]`)?.focus();
      };
      target.dataset.key = key;
      target.addEventListener("click", choose);
      target.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          choose();
        }
      });
      marks.classList.toggle("chart-dimmed", selected !== null && selected !== key);
    }

    function hover(target, marks, lines) {
      const show = (event) => {
        marks.classList.add("chart-hover");
        const box = plot.getBoundingClientRect();
        const point = event.clientX === undefined ? target.getBoundingClientRect() : { left: event.clientX, top: event.clientY };
        showTip(lines, point.left - box.left, point.top - box.top);
      };
      target.addEventListener("pointermove", show);
      target.addEventListener("focus", show);
      for (const name of ["pointerleave", "blur"]) {
        target.addEventListener(name, () => {
          marks.classList.remove("chart-hover");
          hideTip();
        });
      }
    }

    // Charts with two axes have room for their names: above the y axis, and below the x axis on the right.
    function frame(height, left, titled = true) {
      return titled
        ? { top: 22, right: 14, bottom: 38, left, width: Math.max(160, width), height }
        : { top: 8, right: 14, bottom: 0, left, width: Math.max(160, width), height };
    }

    function axisTitles(group, box, across, up) {
      group.append(
        svg("text", { class: "chart-axis chart-axis-title", x: box.width - box.right, y: box.height - 4, "text-anchor": "end" }, across),
        svg("text", { class: "chart-axis chart-axis-title", x: 0, y: 11 }, up),
      );
    }

    function yAxis(group, box, domain, ticks, format) {
      const y = linear(domain, [box.height - box.bottom, box.top]);
      for (const tick of ticks) {
        group.append(
          svg("line", { class: "chart-grid", x1: box.left, x2: box.width - box.right, y1: y(tick), y2: y(tick) }),
          svg("text", { class: "chart-axis", x: box.left - 6, y: y(tick), "text-anchor": "end", "dominant-baseline": "middle" }, format(tick)),
        );
      }
      return y;
    }

    function xLabels(group, box, x, ticks, format) {
      const room = (box.width - box.left - box.right) / Math.max(1, ticks.length);
      let last = -Infinity;
      for (const tick of ticks) {
        const text = format(tick);
        const position = x(tick);
        // Skip labels that would overlap.
        if (position - last < Math.max(room * 0.6, text.length * 6.5 + 8)) {
          continue;
        }
        last = position;
        group.append(svg("text", {
          class: "chart-axis", x: position, y: box.height - box.bottom + 16, "text-anchor": "middle",
        }, text));
      }
    }

    const leftFor = (labels) => Math.min(70, 12 + Math.max(...labels.map((text) => text.length)) * 6.5);

    function histogram(group) {
      const { bins } = chart;
      const height = HEIGHT[size];
      const top = Math.max(...bins.map((bin) => bin.count));
      const domain = niceDomain(0, top, 4, true);
      const ticks = valueTicks(domain[0], domain[1], 4);
      const box = frame(height, leftFor(ticks.map(formatValue)));
      const y = yAxis(group, box, domain, ticks, formatValue);
      axisTitles(group, box, chart.x.name, "rows");
      const x = linear([bins[0].from, bins.at(-1).to], [box.left, box.width - box.right]);
      const columns = Math.max(4, Math.floor((box.width - box.left - box.right) / 60));
      xLabels(group, box, x, valueTicks(bins[0].from, bins.at(-1).to, columns).filter((tick) => tick <= bins.at(-1).to), formatValue);
      bins.forEach((bin, index) => {
        const [left, right] = [x(bin.from) + 1, x(bin.to) - 1];
        const marks = svg("g", { class: "chart-mark" });
        if (bin.count) {
          marks.append(svg("path", { d: barPath(left, Math.max(left + 1, right), y(0), y(bin.count), "top") }));
        }
        const target = svg("rect", { class: "chart-hit", x: x(bin.from), y: box.top, width: x(bin.to) - x(bin.from), height: y(0) - box.top });
        const label = `${chart.x.name} ${formatValue(bin.from)} to ${formatValue(bin.to)}: ${count(bin.count, "row")}`;
        hover(target, marks, [count(bin.count, "row"), `${chart.x.name} ${formatValue(bin.from)} to under ${formatValue(bin.to)}`]);
        if (bin.count) {
          makeSelectable(target, index, { column: chart.x.name, from: bin.from, to: bin.to }, label, marks);
        }
        group.append(marks, target);
      });
      group.append(svg("line", { class: "chart-baseline", x1: box.left, x2: box.width - box.right, y1: y(0), y2: y(0) }));
      return height;
    }

    function bars(group) {
      const rows = chart.bars.map((bar) => ({ ...bar, key: bar.label }));
      if (chart.other?.value !== null && chart.other) {
        rows.push({ label: count(chart.other.groups, "other"), value: chart.other.value, other: true });
      }
      const height = rows.length * BAR_ROW + 8;
      const values = rows.map(({ value }) => value ?? 0);
      const domain = [Math.min(0, ...values), Math.max(0, ...values)];
      const labelWidth = Math.min(width * 0.4, 12 + Math.max(...rows.map(({ label }) => label.length)) * 6.5);
      const valueWidth = 12 + Math.max(...values.map((value) => formatValue(value).length)) * 6.5;
      const box = frame(height, labelWidth, false);
      const x = linear(domain[1] > domain[0] ? domain : [0, 1], [box.left, box.width - box.right - valueWidth]);
      rows.forEach((row, index) => {
        const middle = box.top + index * BAR_ROW + BAR_ROW / 2;
        const marks = svg("g", { class: row.other ? "chart-mark chart-other" : "chart-mark" });
        const negative = (row.value ?? 0) < 0;
        if (row.value) {
          marks.append(svg("path", {
            d: barPath(x(0), x(row.value), middle - BAR_THICKNESS / 2, middle + BAR_THICKNESS / 2, negative ? "left" : "right"),
          }));
        }
        const name = svg("text", { class: "chart-label", x: box.left - 8, y: middle, "text-anchor": "end", "dominant-baseline": "middle" });
        // Long labels are cut off. The tooltip has the whole label.
        const room = Math.floor((box.left - 12) / 6.5);
        name.textContent = row.label.length > room ? `${row.label.slice(0, Math.max(1, room - 1))}…` : row.label;
        const value = svg("text", {
          class: "chart-value", x: (row.value ?? 0) < 0 ? x(0) + 6 : x(row.value ?? 0) + 6, y: middle, "dominant-baseline": "middle",
        }, formatValue(row.value));
        const target = svg("rect", { class: "chart-hit", x: 0, y: middle - BAR_ROW / 2, width: box.width, height: BAR_ROW });
        hover(target, marks, [row.label, measured(chart, row.value)]);
        if (!row.other) {
          makeSelectable(target, row.key, { column: chart.x.name, value: row.label }, `${row.label}: ${measured(chart, row.value)}`, marks);
        }
        group.append(marks, name, value, target);
      });
      group.append(svg("line", { class: "chart-baseline", x1: x(0), x2: x(0), y1: box.top, y2: height - 4 }));
      return height;
    }

    function line(group) {
      const { points } = chart;
      const height = HEIGHT[size];
      const values = points.map(([, value]) => value).filter((value) => value !== null);
      if (!values.length) {
        values.push(0);
      }
      const counted = !chart.y.name || ["count", "sum"].includes(chart.y.aggregate);
      const domain = niceDomain(Math.min(...values), Math.max(...values), 4, counted);
      const ticks = valueTicks(domain[0], domain[1], 4).filter((tick) => tick >= domain[0] && tick <= domain[1]);
      const box = frame(height, leftFor(ticks.map(formatValue)));
      const y = yAxis(group, box, domain, ticks, formatValue);
      axisTitles(group, box, chart.x.name, chart.y.name ? `${chart.y.aggregate} of ${chart.y.name}` : "rows");
      const first = points[0][0];
      const last = points.length > 1 ? points.at(-1)[0] : first + (chart.x.time ? DAY : 1);
      const x = linear([first, last], [box.left, box.width - box.right]);
      const columns = Math.max(3, Math.floor((box.width - box.left - box.right) / 80));
      const unit = chart.x.time ? (chart.step ?? timeTicks(first, last, columns).unit) : null;
      if (chart.x.time) {
        const { ticks: times, unit: tickUnit } = timeTicks(first, last, columns);
        xLabels(group, box, x, times, (time) => formatTime(time, tickUnit));
      } else {
        xLabels(group, box, x, valueTicks(first, last, columns).filter((tick) => tick >= first && tick <= last), formatValue);
      }
      // A gap in the line where a point has no value.
      let path = "";
      let drawing = false;
      for (const [position, value] of points) {
        if (value === null) {
          drawing = false;
          continue;
        }
        path += `${drawing ? "L" : "M"}${x(position).toFixed(1)},${y(value).toFixed(1)}`;
        drawing = true;
      }
      group.append(svg("path", { class: "chart-line", d: path }));
      if (points.length === 1 || points.filter(([, value]) => value !== null).length < 20) {
        for (const [position, value] of points) {
          if (value !== null) group.append(svg("circle", { class: "chart-dot", cx: x(position), cy: y(value), r: 4 }));
        }
      }
      const cross = svg("line", { class: "chart-cross", y1: box.top, y2: height - box.bottom, visibility: "hidden" });
      const dot = svg("circle", { class: "chart-dot", r: 4, visibility: "hidden" });
      const area = svg("rect", { class: "chart-hit", x: box.left, y: box.top, width: box.width - box.left - box.right, height: height - box.top - box.bottom });
      area.addEventListener("pointermove", (event) => {
        const bounds = plot.getBoundingClientRect();
        const pointer = event.clientX - bounds.left;
        let nearest = points[0];
        for (const point of points) {
          if (Math.abs(x(point[0]) - pointer) < Math.abs(x(nearest[0]) - pointer)) nearest = point;
        }
        const [position, value] = nearest;
        cross.setAttribute("x1", x(position));
        cross.setAttribute("x2", x(position));
        cross.setAttribute("visibility", "visible");
        dot.setAttribute("visibility", value === null ? "hidden" : "visible");
        dot.setAttribute("cx", x(position));
        dot.setAttribute("cy", value === null ? 0 : y(value));
        const where = chart.x.time ? formatTime(position, unit) : `${chart.x.name} ${formatValue(position)}`;
        showTip([measured(chart, value), where], x(position), value === null ? box.top : y(value));
      });
      area.addEventListener("pointerleave", () => {
        cross.setAttribute("visibility", "hidden");
        dot.setAttribute("visibility", "hidden");
        hideTip();
      });
      group.append(cross, dot, area);
      return height;
    }

    function scatter(group) {
      const { points } = chart;
      const height = HEIGHT[size];
      const across = points.map(([value]) => value);
      const up = points.map(([, value]) => value);
      const domainY = niceDomain(Math.min(...up), Math.max(...up), 4, false);
      const ticksY = valueTicks(domainY[0], domainY[1], 4).filter((tick) => tick >= domainY[0] && tick <= domainY[1]);
      const box = frame(height, leftFor(ticksY.map(formatValue)));
      const y = yAxis(group, box, domainY, ticksY, formatValue);
      axisTitles(group, box, chart.x.name, chart.y.name);
      const domainX = niceDomain(Math.min(...across), Math.max(...across), 5, false);
      const x = linear(domainX, [box.left + 4, box.width - box.right - 4]);
      const columns = Math.max(3, Math.floor((box.width - box.left - box.right) / 70));
      xLabels(group, box, x, valueTicks(domainX[0], domainX[1], columns).filter((tick) => tick >= domainX[0] && tick <= domainX[1]), formatValue);
      const dots = svg("g", { class: "chart-dots" });
      for (const [a, b] of points) {
        dots.append(svg("circle", { cx: x(a).toFixed(1), cy: y(b).toFixed(1), r: 4 }));
      }
      const ring = svg("circle", { class: "chart-dot", r: 5, visibility: "hidden" });
      const area = svg("rect", { class: "chart-hit", x: box.left, y: box.top, width: box.width - box.left - box.right, height: height - box.top - box.bottom });
      area.addEventListener("pointermove", (event) => {
        const bounds = plot.getBoundingClientRect();
        const [px, py] = [event.clientX - bounds.left, event.clientY - bounds.top];
        let nearest = null;
        let distance = 16 ** 2;
        for (const point of points) {
          const away = (x(point[0]) - px) ** 2 + (y(point[1]) - py) ** 2;
          if (away < distance) [nearest, distance] = [point, away];
        }
        if (!nearest) {
          ring.setAttribute("visibility", "hidden");
          hideTip();
          return;
        }
        ring.setAttribute("cx", x(nearest[0]));
        ring.setAttribute("cy", y(nearest[1]));
        ring.setAttribute("visibility", "visible");
        showTip([nearest[2] ?? "No name", `${chart.x.name}: ${formatValue(nearest[0])}`, `${chart.y.name}: ${formatValue(nearest[1])}`],
          x(nearest[0]), y(nearest[1]));
      });
      area.addEventListener("pointerleave", () => {
        ring.setAttribute("visibility", "hidden");
        hideTip();
      });
      group.append(dots, ring, area);
      return height;
    }

    function draw(force = false) {
      const measured = Math.round(plot.clientWidth);
      if (!measured || (measured === width && !force)) {
        return;
      }
      width = measured;
      const group = svg("g");
      const empty = { bar: !chart.bars?.length, line: !chart.points?.length, scatter: !chart.points?.length, histogram: !chart.bins?.length }[chart.type];
      if (empty) {
        plot.replaceChildren(create("p", "chart-note", "Nothing to draw."));
        return;
      }
      const height = { histogram, bar: bars, line, scatter }[chart.type](group);
      const picture = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": `${chart.title}. ${caption.textContent}` }, group);
      plot.replaceChildren(picture, tip);
      hideTip();
    }

    const observer = new ResizeObserver(() => draw());
    observer.observe(plot);
    requestAnimationFrame(() => draw());
    return {
      // Shows all rows again, when the globe shows something else.
      clearSelection() {
        if (selected !== null) {
          selected = null;
          draw(true);
        }
      },
    };
  }

  return { drawChart, formatValue, chartCaption, timeTicks, valueTicks };
})();

if (typeof module !== "undefined") {
  module.exports = { formatValue, chartCaption, timeTicks, valueTicks };
}
