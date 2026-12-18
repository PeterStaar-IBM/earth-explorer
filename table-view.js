// Shows one dataset as a table, a page at a time. Click a column to sort by it.
// Tables that people make can be edited: their cells, rows and columns. Saving makes a new version.
const { createTableView, cellText, editText, KINDS } = (() => {
  const PAGE_ROWS = 100;
  // Larger tables can be changed in the chat.
  const MAX_EDIT_ROWS = 5_000;
  const NUMBER = /^(?:DOUBLE|FLOAT|DECIMAL|U?(?:BIG|HUGE|SMALL|TINY)?INT|INTEGER|UINTEGER)/;
  const SOURCE = /^https:\/\/www\.(?:openstreetmap|wikidata)\.org\//;
  const WEB = /^https?:\/\/\S+$/;
  const KINDS = {
    text: "Text", number: "Number", integer: "Whole number", boolean: "Yes or no", date: "Date",
    timestamp: "Date and time", choice: "Choice", url: "Link", coordinate: "Coordinate",
  };

  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  function button(text, className, onClick, label) {
    const node = create("button", className, text);
    node.type = "button";
    node.addEventListener("click", onClick);
    if (label) {
      node.setAttribute("aria-label", label);
      node.title = label;
    }
    return node;
  }

  // How many rows have a value, without rounding to a misleading 0% or 100%.
  function share(part, whole) {
    const percent = Math.round((part / whole) * 100);
    return part && !percent ? "<1%" : part < whole && percent === 100 ? ">99%" : `${percent}%`;
  }

  function isCoordinate(value) {
    return value !== null && typeof value === "object" && "latitude" in value && "longitude" in value;
  }

  function cellText(value) {
    if (isCoordinate(value)) {
      return value.latitude === null ? "" : `${value.latitude}, ${value.longitude}`;
    }
    if (value !== null && typeof value === "object") {
      return Array.isArray(value) ? value.map(cellText).join(", ")
        : Object.entries(value).map(([key, item]) => `${key}=${cellText(item)}`).join(", ");
    }
    if (typeof value === "boolean") {
      return value ? "yes" : "no";
    }
    return value === null || value === undefined ? "" : String(value);
  }

  // A value as the text of its input while editing.
  function editText(kind, value) {
    if (value === null || value === undefined) {
      return "";
    }
    if (kind === "boolean") {
      return value ? "true" : "false";
    }
    if (kind === "timestamp") {
      // What an input for a date and time accepts: 2026-12-18T14:30.
      return String(value).replace(" ", "T").slice(0, 16);
    }
    return cellText(value);
  }

  function drawCell(value, column) {
    const text = cellText(value);
    const cell = create("td", NUMBER.test(column.type) ? "number" : "");
    if (SOURCE.test(text) || (column.kind === "url" && WEB.test(text))) {
      const link = create("a", "", text.replace(/^https?:\/\/(?:www\.)?/, ""));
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

  function createTableView({ element, call, onSaved, onEditing }) {
    const table = element.querySelector("table");
    const scroller = element.querySelector(".table-scroller");
    const position = element.querySelector(".table-position");
    const tools = element.querySelector(".table-tools");
    const [previous, next] = element.querySelectorAll(".table-pages button");
    let latest = 0;
    let state = null;
    // The table while it is being edited: its columns, and its rows as the text of their inputs.
    let edit = null;
    let permissions = { editable: false, copyable: false };

    function setMessage(text) {
      position.textContent = text;
    }

    function drawTools() {
      if (edit) {
        const save = button("Save", "", () => saveEdit());
        save.disabled = edit.saving;
        tools.replaceChildren(
          create("span", "model-detail", edit.dirty ? "Changed, not saved yet" : "Editing"),
          button("Add row", "text-button", addRow), button("Add column", "text-button", addColumn),
          button("Cancel", "text-button", () => stopEditing(true)), save,
        );
        return;
      }
      tools.replaceChildren(
        ...(permissions.editable ? [button("Edit", "text-button", startEditing)] : []),
        ...(permissions.copyable ? [button("Edit a copy", "text-button", copyTable)] : []),
      );
    }

    function drawHeader({ columns, total }) {
      const row = document.createElement("tr");
      row.append(...columns.map(({ name, type, filled, kind }) => {
        const sorted = state.sort === name;
        const sort = create("button", "", name, sorted ? (state.descending ? " ↓" : " ↑") : "");
        sort.type = "button";
        // Up, then down, then the original order.
        sort.addEventListener("click", () => load({
          offset: 0, sort: sorted && state.descending ? null : name, descending: sorted && !state.descending,
        }, name));
        const shown = KINDS[kind]?.toLowerCase() ?? (type.startsWith("MAP") ? "key=value" : type.toLowerCase());
        const details = `${shown}${filled < total ? ` · ${share(filled, total)} filled` : ""}`;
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
        state.total = total;
        const left = scroller.scrollLeft;
        table.replaceChildren(drawHeader(page), create("tbody", "", ...rows.map((row) =>
          create("tr", "", ...row.map((value, index) => drawCell(value, columns[index]))))));
        scroller.scrollTo(left, 0);
        setMessage(total
          ? `Rows ${(offset + 1).toLocaleString("en")}–${(offset + rows.length).toLocaleString("en")} of ${total.toLocaleString("en")}`
          : "This table has no rows yet.");
        previous.disabled = offset === 0;
        next.disabled = offset + rows.length >= total;
        previous.hidden = next.hidden = total <= PAGE_ROWS;
        table.querySelectorAll("th button")[columns.findIndex(({ name }) => name === focused)]?.focus();
      } catch (error) {
        if (current === latest) {
          setMessage(error.message);
        }
      } finally {
        if (current === latest) {
          scroller.setAttribute("aria-busy", "false");
        }
      }
    }

    // Editing

    function changed() {
      if (!edit.dirty) {
        edit.dirty = true;
        drawTools();
      }
    }

    // An input for one value, which fits the kind of its column.
    function valueInput(column, value, onInput, label) {
      let input;
      if (column.kind === "other") {
        return create("span", "model-detail", cellText(value));
      }
      if (column.kind === "choice" || column.kind === "boolean") {
        const options = column.kind === "boolean" ? [["true", "yes"], ["false", "no"]]
          : column.options.map((option) => [option, option]);
        input = create("select", "");
        input.append(new Option("", ""), ...options.map(([key, text]) => new Option(text, key)));
        // A value that is no longer an option stays visible, so that it can be changed.
        if (value && !options.some(([key]) => key === value)) {
          input.append(new Option(`${value} (not an option)`, value));
        }
      } else {
        input = create("input", "");
        input.type = { date: "date", timestamp: "datetime-local" }[column.kind] ?? "text";
        if (column.kind === "number" || column.kind === "integer") {
          input.inputMode = column.kind === "number" ? "decimal" : "numeric";
        }
        input.placeholder = { coordinate: "46.54, 10.13", url: "https://" }[column.kind] ?? "";
      }
      input.value = value;
      input.setAttribute("aria-label", label);
      input.addEventListener(input.tagName === "SELECT" ? "change" : "input", () => {
        onInput(input.value);
        changed();
      });
      return input;
    }

    function columnHeader(column, index) {
      const name = create("input", "column-name");
      name.value = column.name;
      name.setAttribute("aria-label", `Name of column ${index + 1}`);
      name.addEventListener("input", () => {
        column.name = name.value;
        changed();
      });
      const kind = create("select", "");
      kind.setAttribute("aria-label", `Type of ${column.name}`);
      if (column.kind === "other") {
        kind.append(new Option(column.stored.toLowerCase(), "other"));
        kind.disabled = true;
      } else {
        kind.append(...Object.entries(KINDS).map(([key, text]) => new Option(text, key)));
      }
      kind.value = column.kind;
      kind.addEventListener("change", () => {
        column.kind = kind.value;
        column.options ??= [];
        changed();
        drawEdit();
      });
      const heading = create("th", "edit-column", create("div", "edit-column-top", name,
        button("×", "text-button", () => removeColumn(index), `Delete column ${column.name}`)), kind);
      if (column.kind === "choice") {
        const options = create("input", "column-options");
        options.value = column.options.join(", ");
        options.placeholder = "rent, buy";
        options.setAttribute("aria-label", `Options of ${column.name}, separated by commas`);
        options.addEventListener("change", () => {
          column.options = [...new Set(options.value.split(/[,|]/).map((option) => option.trim()).filter(Boolean))];
          changed();
          drawEdit();
        });
        heading.append(options);
      }
      heading.scope = "col";
      return heading;
    }

    function drawEdit(focus = null) {
      const { columns, rows, offset } = edit;
      const left = scroller.scrollLeft;
      const top = scroller.scrollTop;
      const header = create("tr", "", create("th", "edit-row-actions", ""), ...columns.map(columnHeader));
      const body = create("tbody", "", ...rows.slice(offset, offset + PAGE_ROWS).map((row, place) => {
        const number = offset + place;
        return create("tr", "",
          create("td", "edit-row-actions", button("×", "text-button", () => removeRow(number), `Delete row ${number + 1}`)),
          ...columns.map((column, index) => create("td", "edit-cell", valueInput(
            column, row[index], (value) => { row[index] = value; }, `${column.name}, row ${number + 1}`,
          ))));
      }));
      table.replaceChildren(create("thead", "", header), body);
      scroller.scrollTo(left, top);
      setMessage(rows.length
        ? `Rows ${(offset + 1).toLocaleString("en")}–${Math.min(rows.length, offset + PAGE_ROWS).toLocaleString("en")} of ${rows.length.toLocaleString("en")}`
        : "No rows yet. Add one.");
      previous.disabled = offset === 0;
      next.disabled = offset + PAGE_ROWS >= rows.length;
      previous.hidden = next.hidden = rows.length <= PAGE_ROWS;
      focus?.();
    }

    function addRow() {
      edit.rows.push(edit.columns.map(() => ""));
      edit.offset = Math.floor((edit.rows.length - 1) / PAGE_ROWS) * PAGE_ROWS;
      changed();
      drawEdit(() => {
        table.querySelector("tbody tr:last-child .edit-cell :is(input, select)")?.focus();
        scroller.scrollTo(0, scroller.scrollHeight);
      });
    }

    function removeRow(number) {
      edit.rows.splice(number, 1);
      edit.offset = Math.min(edit.offset, Math.max(0, Math.floor((edit.rows.length - 1) / PAGE_ROWS) * PAGE_ROWS));
      changed();
      drawEdit();
    }

    function addColumn() {
      const names = new Set(edit.columns.map(({ name }) => name.toLowerCase()));
      let number = edit.columns.length + 1;
      while (names.has(`column ${number}`)) number += 1;
      edit.columns.push({ name: `column ${number}`, kind: "text", options: [] });
      edit.rows.forEach((row) => row.push(""));
      changed();
      drawEdit(() => {
        const names = table.querySelectorAll(".column-name");
        names[names.length - 1]?.select();
        scroller.scrollTo(scroller.scrollWidth, scroller.scrollTop);
      });
    }

    function removeColumn(index) {
      if (edit.columns.length === 1) {
        setMessage("A table needs at least one column.");
        return;
      }
      edit.columns.splice(index, 1);
      edit.rows.forEach((row) => row.splice(index, 1));
      changed();
      drawEdit();
    }

    async function startEditing() {
      const current = ++latest;
      setMessage("Loading the table…");
      try {
        if (state.total > MAX_EDIT_ROWS) {
          throw new Error(`This table has ${state.total.toLocaleString("en")} rows. Tables of up to ${MAX_EDIT_ROWS.toLocaleString("en")} rows can be edited here, larger ones in the chat.`);
        }
        let rows = [];
        let columns = [];
        for (let offset = 0; offset === 0 || offset < state.total; offset += 500) {
          const page = await call("assetRows", { asset: state.asset, offset, limit: 500 });
          ({ columns } = page);
          rows = rows.concat(page.rows);
          state.total = page.total;
        }
        if (current !== latest) {
          return;
        }
        const editing = columns.map(({ name, kind, options, type }) => ({
          name, kind: kind ?? "other", options: options ?? [], ...(kind === "other" || !kind ? { stored: type } : {}),
        }));
        edit = {
          base: state.asset, columns: editing, offset: 0, dirty: false, saving: false,
          rows: rows.map((row) => row.map((value, index) => (editing[index].kind === "other" ? value : editText(editing[index].kind, value)))),
        };
        onEditing?.(true);
        drawTools();
        drawEdit(() => table.querySelector(".edit-cell :is(input, select), .column-name")?.focus());
      } catch (error) {
        if (current === latest) {
          setMessage(error.message);
        }
      }
    }

    function stopEditing(reload) {
      edit = null;
      onEditing?.(false);
      drawTools();
      if (reload) {
        load({ offset: 0 });
      }
    }

    async function saveEdit() {
      edit.saving = true;
      drawTools();
      const columns = edit.columns.map(({ name, kind, options, stored }) => ({
        name, kind, ...(kind === "choice" ? { options } : {}), ...(stored ? { stored } : {}),
      }));
      try {
        const { reference } = await call("editAsset", edit.base, columns, edit.rows);
        edit.dirty = false;
        stopEditing(false);
        await onSaved?.(reference);
      } catch (error) {
        if (edit) {
          edit.saving = false;
          drawTools();
        }
        setMessage(`Not saved. ${error.message}`);
      }
    }

    async function copyTable() {
      setMessage("Making a copy…");
      try {
        const { reference } = await call("copyAsset", state.asset);
        await onSaved?.(reference, true);
      } catch (error) {
        setMessage(error.message);
      }
    }

    previous.addEventListener("click", () => {
      if (edit) {
        edit.offset = Math.max(0, edit.offset - PAGE_ROWS);
        drawEdit();
      } else {
        load({ offset: Math.max(0, state.offset - PAGE_ROWS) });
      }
    });
    next.addEventListener("click", () => {
      if (edit) {
        edit.offset += PAGE_ROWS;
        drawEdit();
      } else {
        load({ offset: state.offset + PAGE_ROWS });
      }
    });

    return {
      // Whether there are changes that would be lost.
      get unsaved() {
        return Boolean(edit?.dirty);
      },
      // editable: the table can be changed. copyable: a copy of it can be changed.
      open(asset, allowed = { editable: false, copyable: false }, { startEdit = false } = {}) {
        edit = null;
        permissions = allowed;
        drawTools();
        table.replaceChildren();
        scroller.scrollTo(0, 0);
        setMessage("Loading the table…");
        const loaded = load({ asset, offset: 0, sort: null, descending: false, total: 0 });
        return startEdit ? loaded.then(startEditing) : loaded;
      },
    };
  }

  return { createTableView, cellText, editText, KINDS };
})();

if (typeof module !== "undefined") {
  module.exports = { cellText, editText, KINDS };
}
