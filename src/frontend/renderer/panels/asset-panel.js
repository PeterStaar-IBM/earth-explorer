// The Assets view: every saved dataset, with its versions and the sessions that use it.
const { createAssetPanel, assetScreen } = (() => {
  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  function button(text, className, onClick) {
    const node = create("button", className, text);
    node.type = "button";
    node.addEventListener("click", onClick);
    return node;
  }

  const dateTime = (time) => new Date(time).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const count = (number, name) => `${number.toLocaleString("en")} ${name}${number === 1 ? "" : "s"}`;

  function createAssetPanel({ element, call, onOpenCollection, onOpenSession }) {
    const list = element.querySelector("#asset-list");
    const cards = element.querySelector(".card-list");
    const details = element.querySelector("#asset-table");
    const back = details.querySelector("#close-table");
    const refresh = details.querySelector("#refresh-table");
    const newButton = element.querySelector("#new-table");
    const newForm = element.querySelector("#new-table-form");
    const table = createTableView({
      element: details,
      call,
      // A saved edit or a copy is a new version or a new table: show that one.
      onSaved: (saved) => open(saved),
      onEditing: (editing) => {
        refresh.hidden = editing;
      },
    });
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    // What is drawn, for the chat, and which request may draw it: the list or one table (screen-context.js).
    const state = screenContext.createViewState({ mode: "list" });
    // The list as last drawn, with its filter, to show again after ← without loading it.
    let listShown = { mode: "list", filters: {} };
    // The list behind an open table may be older than it: it is loaded again when you go back to it.
    let stale = true;
    // Only the members of a collection, when one is chosen: { id, name }.
    let filtered = null;
    const filter = create("p", "model-detail collection-filter");
    filter.hidden = true;
    cards.before(filter);
    // The rows and their menu, as in the Library (detail-view.js).
    const rowMenu = createRowMenu(element);
    const listAssets = () => update("assets", null, filtered?.id);
    const pager = createListPager(cards, { onMore: (cursor) => more(cursor), onRefresh: () => listAssets() });

    // Loads the first page of the list, or does something that answers with it.
    async function update(method, ...args) {
      if (table.unsaved) {
        message.textContent = "Save or cancel the changes to the table first.";
        return;
      }
      const current = state.begin({ mode: "list" });
      closeTable();
      message.textContent = "Loading the assets…";
      try {
        const page = await call(method, ...args);
        if (!state.isLatest(current)) {
          return;
        }
        stale = false;
        // Another action answers with the whole list.
        filtered = page.collection ?? null;
        filter.hidden = !filtered;
        filter.replaceChildren(...(filtered ? [`Only the collection “${filtered.name}” · `,
          button("Open it", "text-button", () => onOpenCollection(filtered)), " · ",
          button("Show all", "text-button", () => {
            filtered = null;
            listAssets();
          })] : []));
        cards.replaceChildren(...page.assets.map(drawAsset));
        pager.update(page, true);
        message.textContent = page.assets.length ? "" : "No datasets yet. Searches add them, and you can ask a chat model to make a table.";
        file.textContent = `${count(page.total, "asset")}, ${formatSize(page.bytes)}. Saved in ${page.directory}`;
        listShown = { mode: "list", filters: { collection_id: filtered?.id } };
        state.drawn(current, listShown);
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
          state.failed(current);
        }
      }
    }

    async function more(cursor) {
      const current = state.more();
      if (current === null) {
        return;
      }
      try {
        const page = await call("assets", cursor, filtered?.id);
        if (state.isLatest(current)) {
          cards.append(...page.assets.map(drawAsset));
          pager.update(page, false);
        }
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
        }
      }
    }

    function closeTable() {
      details.hidden = true;
      closeDetail(element);
      list.hidden = false;
    }

    function openTable(asset, version, chart = null, options = {}) {
      message.textContent = "";
      // A chart from the chat, larger. Its bars only work in the chat, next to the globe.
      const chartBox = details.querySelector(".asset-chart");
      chartBox.hidden = !chart;
      chartBox.replaceChildren();
      details.querySelector("h3").textContent = asset.title;
      const { recipe } = version;
      const inputs = recipe?.inputs?.map(({ title, version: number }) => `${title} (version ${number})`).join(", ");
      details.querySelector(".table-origin").textContent = [
        `Version ${version.number}`, count(version.rows, "row"), count(version.columns.length, "column"),
        formatSize(version.bytes), dateTime(version.created), inputs && `made from ${inputs}`,
        recipe?.type === "edited" && `edited from version ${recipe.from_version}`,
        { app: "made in the app", chat: "made in a chat", analysis: "from an analysis job" }[recipe?.type], asset.license,
      ].filter(Boolean).join(" · ");
      // What the list no longer shows: the ID, the versions, the sessions and the collections.
      detailsBox({ box: details.querySelector(".table-about"), rows: aboutTable(asset, version) });
      const sql = details.querySelector(".table-sql");
      sql.hidden = !recipe?.sql;
      sql.querySelector("pre").textContent = recipe?.sql ?? "";
      refresh.onclick = () => showLatest(version);
      refresh.hidden = false;
      list.hidden = true;
      details.hidden = false;
      openDetail(element, () => back.click());
      element.scrollTop = 0;
      back.focus();
      if (chart) {
        drawChart(chartBox, chart, { size: "large" });
      }
      const newest = version.number === asset.versions.at(-1).number;
      const searched = asset.origin?.type === "search";
      // The saved table and its version are open: for the chat, at once, whatever request drew it.
      state.show({ mode: "table", asset: version.reference });
      return table.open(version.reference, { editable: newest && !searched, copyable: searched || !newest }, options);
    }

    // Refresh: the latest version of the open table, such as after the chat changed it. What is there stays as it is,
    // sorted and scrolled, when there is no newer one.
    async function showLatest(version) {
      const current = state.more();
      if (current === null) {
        return;
      }
      refresh.disabled = true;
      message.textContent = "Looking for a newer version…";
      try {
        const { asset } = await call("assetByReference", version.reference);
        if (!state.isLatest(current)) {
          return;
        }
        const newest = asset.versions.at(-1);
        if (newest.number === version.number) {
          message.textContent = "This is the latest version.";
          return;
        }
        stale = true;
        const opened = openTable(asset, newest);
        refresh.focus();
        await opened;
        message.textContent = `Version ${newest.number}, instead of version ${version.number}.`;
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
        }
      } finally {
        refresh.disabled = false;
      }
    }

    back.addEventListener("click", () => {
      if (table.unsaved) {
        message.textContent = "Save or cancel the changes to the table first.";
        return;
      }
      closeTable();
      if (stale) {
        listAssets();
      } else {
        state.show(listShown);
        cards.querySelector("button")?.focus();
      }
    });

    // One version, in the page of a table: what it holds, Open and Move to the trash. The open one has no Open.
    function drawVersion(asset, version, current) {
      const row = create("div", "asset-version");
      const users = asset.sessions.filter(({ versions }) => versions.includes(version.number));
      const actions = create("span", "server-actions");
      const open = version.number === current ? create("span", "model-detail", "open now")
        : button("Open", "text-button", () => openTable(asset, version));
      const remove = button("Move to the trash", "text-button", () => {
        const warning = users.length
          ? `${count(users.length, "session")} can no longer show it. Move it to the trash?` : "Move it to the trash?";
        const keep = button("Keep", "text-button", () => {
          actions.replaceChildren(open, remove);
          remove.focus();
        });
        actions.replaceChildren(create("span", "model-detail", warning), keep,
          button("Move to the trash", "text-button danger", () => update("deleteAsset", asset.id, version.number)));
        keep.focus();
      });
      actions.append(open, remove);
      row.append(create("span", "", `Version ${version.number}`),
        create("span", "model-detail", `${dateTime(version.created)} · ${count(version.rows, "row")} · ${count(version.columns.length, "column")} · ${formatSize(version.bytes)}`),
        actions);
      return row;
    }

    function sessionLinks(asset) {
      return asset.sessions.length
        ? create("p", "model-detail", "Used in: ", ...asset.sessions.flatMap((session, index) => [
          index ? ", " : "", button(session.summary ?? session.started, "text-button", () => onOpenSession(session))]))
        : create("p", "model-detail", "Not used in a session");
    }

    // Details: a table of what the list doesn't show, to read. A version goes to the trash from the ⋯ menu.
    function aboutTable(asset, version) {
      const { recipe } = version;
      const versionLine = (each) => [`Version ${each.number}`, dateTime(each.created), count(each.rows, "row"),
        formatSize(each.bytes)].join(" · ");
      return [
        ["ID", idValue(asset.id)],
        ["License", asset.license],
        ["Rows", version.rows.toLocaleString("en")],
        ["Columns", version.columns.map((column) => column.name).join(", ")],
        ["Size", formatSize(version.bytes)],
        ["Saved", dateTime(version.created)],
        ["Made", { search: "by a search", app: "in the app", chat: "in a chat", analysis: "by an analysis job", edited: `edited from version ${recipe?.from_version}` }[recipe?.type ?? asset.origin?.type]],
        ["Made from", recipe?.inputs?.map(({ title, version: number }) => `${title} (version ${number})`)],
        ["Versions", [...asset.versions].reverse().map(versionLine)],
        ["Used in", asset.sessions.map((session) => session.summary ?? session.started)],
        ["Collections", asset.collections.map((collection) => collection.name).join(", ")],
      ];
    }

    // Shows something below a row, with Close; as in the Library.
    function showExtra(row, ...content) {
      const close = button("Close", "text-button", () => {
        row.extra.hidden = true;
        row.extra.replaceChildren();
        row.querySelector(".row-menu-button").focus();
      });
      row.extra.replaceChildren(...content, create("div", "form-actions", close));
      row.extra.hidden = false;
      return close;
    }

    // Every version to the trash, after you confirm, newest first.
    function confirmTrash(asset, row) {
      const versions = asset.versions.length;
      const used = asset.sessions.length ? `${count(asset.sessions.length, "session")} can no longer show it. ` : "";
      const move = button("Move to the trash", "danger", async () => {
        move.disabled = true;
        for (const version of [...asset.versions].reverse().slice(0, -1)) {
          try {
            await call("deleteAsset", asset.id, version.number);
          } catch (error) {
            message.textContent = error.message;
            return;
          }
        }
        await update("deleteAsset", asset.id, asset.versions[0].number);
      });
      const keep = showExtra(row, create("p", "", `${used}Move ${versions > 1 ? `all ${versions} versions` : "it"} to the trash?`));
      keep.textContent = "Keep";
      keep.after(move);
      move.focus();
    }

    function openMenu(asset, row, anchor) {
      const current = asset.versions.at(-1);
      const items = [
        { text: "Open", action: () => openTable(asset, current) },
        { text: "Add to a collection…", action: () => {
          const line = collectionChips(asset, {
            call, onOpen: onOpenCollection, onChanged: () => listAssets(),
            onError: (error) => { message.textContent = error.message; },
          });
          showExtra(row, line);
          line.startAdding();
        } },
      ];
      if (asset.versions.length > 1) {
        items.push({ text: `Versions (${asset.versions.length})…`, action: () =>
          showExtra(row, ...[...asset.versions].reverse().map((version) => drawVersion(asset, version, null))) });
      }
      if (asset.sessions.length) {
        items.push({ text: `Used in ${count(asset.sessions.length, "session")}…`, action: () => showExtra(row, sessionLinks(asset)) });
      }
      items.push({ text: `Copy the ID (${asset.id.slice(0, 8)})`, action: () => navigator.clipboard.writeText(asset.id.slice(0, 8))
        .then(() => { message.textContent = `Copied ${asset.id.slice(0, 8)}.`; })
        .catch((error) => { message.textContent = error.message; }) });
      items.push("-", { text: "Move to the trash…", action: () => confirmTrash(asset, row), danger: true });
      rowMenu.open(anchor, items);
    }

    // One row, as in the Library: the title, one line with the rows, columns, size and source, the collections,
    // and a menu. The rest is in the page of the table.
    function drawAsset(asset) {
      const current = asset.versions.at(-1);
      const source = (asset.license ?? "").replace(/^©\s*/, "").replace(/\s*\(.*\)$/, "");
      return listRow({
        picture: labelPicture(current.rows > 999 ? `${Math.round(current.rows / 1000)}K` : String(current.rows), "asset-rows"),
        title: asset.title,
        line: [rowId(asset.id), " · ", [count(current.rows, "row"), count(current.columns.length, "column"), formatSize(current.bytes), source,
          dateTime(current.created)].filter(Boolean).join(" · "),
        ...(current.number > 1 ? [" · ", create("span", "document-version", `v${current.number}`)] : [])],
        chips: asset.collections.map((collection) => button(collection.name, "collection-chip", () => onOpenCollection(collection))),
        onOpen: () => openTable(asset, current),
        menu: (row, anchor) => openMenu(asset, row, anchor),
      });
    }

    // Opens the table that a reference such as 3f0c1a2b_v1 means, with a chart of it if there is one.
    // It doesn't need the list, which may not show the table on its first page.
    async function open(reference, chart = null, options = {}) {
      if (table.unsaved) {
        message.textContent = "Save or cancel the changes to the table first.";
        return;
      }
      const current = state.begin({ mode: "table" });
      message.textContent = "Opening the table…";
      try {
        const { asset, version } = await call("assetByReference", reference);
        if (state.isLatest(current)) {
          // A table that was just saved isn't in the list yet.
          stale = true;
          await openTable(asset, version, chart, options);
        }
      } catch (error) {
        if (state.isLatest(current)) {
          closeTable();
          message.textContent = error.message;
          state.failed(current);
        }
      }
    }

    newButton.addEventListener("click", () => {
      if (table.unsaved) {
        message.textContent = "Save or cancel the changes to the table first.";
        return;
      }
      closeTable();
      newForm.hidden = false;
      newForm.elements.title.focus();
    });
    element.querySelector("#cancel-new-table").addEventListener("click", () => {
      newForm.hidden = true;
      newForm.reset();
    });
    // A new table starts with one column, and opens to be edited.
    newForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        const { reference } = await call("createAsset", newForm.elements.title.value, [{ name: "name", kind: "text" }]);
        newForm.hidden = true;
        newForm.reset();
        await open(reference, null, { startEdit: true });
      } catch (error) {
        message.textContent = error.message;
      }
    });

    // All tables, or only the members of a collection.
    function load(collection = null) {
      filtered = collection;
      return listAssets();
    }

    return { load, open, get unsaved() { return table.unsaved; }, screen: () => assetScreen(state.now) };
  }

  // What the Assets view shows, for the chat (screen-context.js): the list with its collection filter, or the saved
  // table that is open, by its version. While loading or after an error, only the mode and status.
  function assetScreen({ mode, status, filters = {}, asset }) {
    if (status !== "ready") {
      return { mode, status };
    }
    if (mode === "list") {
      return { mode, status, ...(filters.collection_id ? { collection_id: filters.collection_id } : {}) };
    }
    return asset ? { mode: "table", status, asset } : null;
  }

  return { createAssetPanel, assetScreen };
})();

if (typeof module !== "undefined") {
  module.exports = { assetScreen };
}
