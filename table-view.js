// Shows one dataset as a table, a page at a time. Click a column to sort by it.
const { createTableView } = (() => {
  const PAGE_ROWS = 100;
  const NUMBER = /^(?:DOUBLE|FLOAT|DECIMAL|U?(?:BIG|HUGE|SMALL|TINY)?INT|INTEGER|UINTEGER)/;
  const SOURCE = /^https:\/\/www\.(?:openstreetmap|wikidata)\.org\//;

  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  // How many rows have a value, without rounding to a misleading 0% or 100%.
  function share(part, whole) {
    const percent = Math.round((part / whole) * 100);
    return part && !percent ? "<1%" : part < whole && percent === 100 ? ">99%" : `${percent}%`;
  }

  function cellText(value) {
    if (value !== null && typeof value === "object") {
      return Array.isArray(value) ? value.map(cellText).join(", ")
        : Object.entries(value).map(([key, item]) => `${key}=${cellText(item)}`).join(", ");
    }
    return value === null ? "" : String(value);
  }

  function drawCell(value, type) {
    const text = cellText(value);
    const cell = create("td", NUMBER.test(type) ? "number" : "");
    if (SOURCE.test(text)) {
      const link = create("a", "", text.replace("https://www.", ""));
      link.href = text;
      link.target = "_blank";
      cell.append(link);
    } else {
      cell.textContent = text;
    }
    // Long values are cut off.
    cell.title = text;
    return cell;
  }

  function createTableView({ element, call }) {
    const table = element.querySelector("table");
    const scroller = element.querySelector(".table-scroller");
    const position = element.querySelector(".table-position");
    const [previous, next] = element.querySelectorAll(".table-pages button");
    let latest = 0;
    let state = null;

    function drawHeader({ columns, total }) {
      const row = document.createElement("tr");
      row.append(...columns.map(({ name, type, filled }) => {
        const sorted = state.sort === name;
        const sort = create("button", "", name, sorted ? (state.descending ? " ↓" : " ↑") : "");
        sort.type = "button";
        // Up, then down, then the original order.
        sort.addEventListener("click", () => load({
          offset: 0, sort: sorted && state.descending ? null : name, descending: sorted && !state.descending,
        }, name));
        const details = `${type.startsWith("MAP") ? "key=value" : type.toLowerCase()}${filled < total ? ` · ${share(filled, total)} filled` : ""}`;
        const heading = create("th", "", sort, create("span", "model-detail", details));
        heading.scope = "col";
        heading.setAttribute("aria-sort", !sorted ? "none" : state.descending ? "descending" : "ascending");
        return heading;
      }));
      return create("thead", "", row);
    }

    async function load(changes, focused = null) {
      const current = ++latest;
      state = { ...state, ...changes };
      const { asset, offset, sort, descending } = state;
      scroller.setAttribute("aria-busy", "true");
      try {
        const page = await call("assetRows", { asset, offset, limit: PAGE_ROWS, sort, descending });
        if (current !== latest) {
          return;
        }
        const { columns, rows, total } = page;
        const left = scroller.scrollLeft;
        table.replaceChildren(drawHeader(page), create("tbody", "", ...rows.map((row) =>
          create("tr", "", ...row.map((value, index) => drawCell(value, columns[index].type))))));
        scroller.scrollTo(left, 0);
        position.textContent = total
          ? `Rows ${(offset + 1).toLocaleString("en")}–${(offset + rows.length).toLocaleString("en")} of ${total.toLocaleString("en")}`
          : "This table has no rows yet.";
        previous.disabled = offset === 0;
        next.disabled = offset + rows.length >= total;
        previous.hidden = next.hidden = total <= PAGE_ROWS;
        table.querySelectorAll("th button")[columns.findIndex(({ name }) => name === focused)]?.focus();
      } catch (error) {
        if (current === latest) {
          position.textContent = error.message;
        }
      } finally {
        if (current === latest) {
          scroller.setAttribute("aria-busy", "false");
        }
      }
    }

    previous.addEventListener("click", () => load({ offset: Math.max(0, state.offset - PAGE_ROWS) }));
    next.addEventListener("click", () => load({ offset: state.offset + PAGE_ROWS }));

    return {
      open(asset) {
        table.replaceChildren();
        scroller.scrollTo(0, 0);
        position.textContent = "Loading the table…";
        return load({ asset, offset: 0, sort: null, descending: false });
      },
    };
  }

  return { createTableView };
})();
