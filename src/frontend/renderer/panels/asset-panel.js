// The Assets view: every saved dataset, with its versions and the sessions that use it.
const { createAssetPanel } = (() => {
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

  function createAssetPanel({ element, call, onOpenCollection, onShow, onOpenSession }) {
    const list = element.querySelector("#asset-list");
    const cards = element.querySelector(".card-list");
    const details = element.querySelector("#asset-table");
    const back = details.querySelector("#close-table");
    const newButton = element.querySelector("#new-table");
    const newForm = element.querySelector("#new-table-form");
    const table = createTableView({
      element: details,
      call,
      // A saved edit or a copy is a new version or a new table: show that one.
      onSaved: (saved) => open(saved),
      onEditing: (editing) => {
        details.querySelector("#show-table").hidden = editing;
      },
    });
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    let latest = 0;
    // The list behind an open table may be older than it: it is loaded again when you go back to it.
    let stale = true;
    // Only the members of a collection, when one is chosen: { id, name }.
    let filtered = null;
    const filter = create("p", "model-detail collection-filter");
    filter.hidden = true;
    cards.before(filter);
    const listAssets = () => update("assets", null, filtered?.id.slice(0, 8));
    const pager = createListPager(cards, { onMore: (cursor) => more(cursor), onRefresh: () => listAssets() });

    // Loads the first page of the list, or does something that answers with it.
    async function update(method, ...args) {
      if (table.unsaved) {
        message.textContent = "Save or cancel the changes to the table first.";
        return;
      }
      const current = ++latest;
      closeTable();
      message.textContent = "Loading the assets…";
      try {
        const page = await call(method, ...args);
        if (current !== latest) {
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
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
      }
    }

    async function more(cursor) {
      const current = ++latest;
      try {
        const page = await call("assets", cursor, filtered?.id.slice(0, 8));
        if (current === latest) {
          cards.append(...page.assets.map(drawAsset));
          pager.update(page, false);
        }
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
      }
    }

    // The reference of the open table, for the chat.
    let shown = null;

    function closeTable() {
      details.hidden = true;
      closeDetail(element);
      list.hidden = false;
      shown = null;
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
        `Version ${version.number}`, dateTime(version.created), inputs && `made from ${inputs}`,
        recipe?.type === "edited" && `edited from version ${recipe.from_version}`,
        { app: "made in the app", chat: "made in a chat" }[recipe?.type], asset.license,
      ].filter(Boolean).join(" · ");
      const sql = details.querySelector(".table-sql");
      sql.hidden = !recipe?.sql;
      sql.querySelector("pre").textContent = recipe?.sql ?? "";
      details.querySelector("#show-table").onclick = () => showOnGlobe(asset, version);
      details.querySelector("#show-table").hidden = false;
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
      shown = version.reference;
      return table.open(version.reference, { editable: newest && !searched, copyable: searched || !newest }, options);
    }

    async function showOnGlobe(asset, version) {
      message.textContent = "";
      try {
        await onShow(asset, version);
      } catch (error) {
        message.textContent = error.message;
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
        cards.querySelector("button")?.focus();
      }
    });

    function drawVersion(asset, version) {
      const row = create("div", "asset-version");
      const users = asset.sessions.filter(({ versions }) => versions.includes(version.number));
      const actions = create("span", "server-actions");
      const remove = button("Delete", "text-button", () => {
        const warning = users.length
          ? `${count(users.length, "session")} can no longer show it. Move it to the trash?` : "Move it to the trash?";
        const keep = button("Keep", "text-button", () => {
          actions.replaceChildren(open, show, remove);
          remove.focus();
        });
        actions.replaceChildren(create("span", "model-detail", warning), keep,
          button("Move to trash", "text-button danger", () => update("deleteAsset", asset.id, version.number)));
        keep.focus();
      });
      const open = button("Open table", "text-button", () => openTable(asset, version));
      const show = button("Show on the globe", "text-button", () => showOnGlobe(asset, version));
      actions.append(open, show, remove);
      row.append(create("span", "", `Version ${version.number}`),
        create("span", "model-detail", `${dateTime(version.created)} · ${count(version.rows, "row")} · ${count(version.columns.length, "column")} · ${formatSize(version.bytes)}`),
        actions);
      return row;
    }

    function drawAsset(asset) {
      const card = create("section", "server");
      card.append(
        create("header", "server-title", create("h3", "", asset.title), create("code", "model-detail", asset.id)),
        ...(asset.license ? [create("p", "model-detail", asset.license)] : []),
        ...[...asset.versions].reverse().map((version) => drawVersion(asset, version)),
      );
      if (asset.sessions.length) {
        const links = asset.sessions.flatMap((session, index) => [
          index ? ", " : "", button(session.summary ?? session.started, "text-button", () => onOpenSession(session)),
        ]);
        card.append(create("p", "model-detail", "Used in: ", ...links));
      } else {
        card.append(create("p", "model-detail", "Not used in a session"));
      }
      card.append(collectionChips(asset, {
        call, onOpen: onOpenCollection, onChanged: () => listAssets(),
        onError: (error) => { message.textContent = error.message; },
      }));
      return card;
    }

    // Opens the table that a reference such as 3f0c1a2b_v1 means, with a chart of it if there is one.
    // It doesn't need the list, which may not show the table on its first page.
    async function open(reference, chart = null, options = {}) {
      if (table.unsaved) {
        message.textContent = "Save or cancel the changes to the table first.";
        return;
      }
      const current = ++latest;
      message.textContent = "Opening the table…";
      try {
        const { asset, version } = await call("assetByReference", reference);
        if (current === latest) {
          // A table that was just saved isn't in the list yet.
          stale = true;
          await openTable(asset, version, chart, options);
        }
      } catch (error) {
        if (current === latest) {
          closeTable();
          message.textContent = error.message;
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

    return { load, open, get unsaved() { return table.unsaved; }, get shown() { return shown; } };
  }

  return { createAssetPanel };
})();
