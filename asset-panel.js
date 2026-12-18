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

  function createAssetPanel({ element, call, onShow, onOpenSession }) {
    const list = element.querySelector("#asset-list");
    const cards = element.querySelector(".card-list");
    const details = element.querySelector("#asset-table");
    const back = details.querySelector("#close-table");
    const table = createTableView({ element: details, call });
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    let latest = 0;
    let known = [];

    async function update(method, ...args) {
      const current = ++latest;
      closeTable();
      message.textContent = "Loading the assets…";
      try {
        const { directory, assets } = await call(method, ...args);
        if (current !== latest) {
          return;
        }
        known = assets;
        cards.replaceChildren(...assets.map(drawAsset));
        const bytes = assets.flatMap(({ versions }) => versions).reduce((sum, version) => sum + version.bytes, 0);
        message.textContent = assets.length ? "" : "No datasets yet. Searches add them, and you can ask a chat model to make a table.";
        file.textContent = `${count(assets.length, "asset")}, ${formatSize(bytes)}. Saved in ${directory}`;
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
      }
    }

    function closeTable() {
      details.hidden = true;
      list.hidden = false;
    }

    function openTable(asset, version, chart = null) {
      message.textContent = "";
      // A chart from the chat, larger. Its bars only work in the chat, next to the globe.
      const chartBox = details.querySelector(".asset-chart");
      chartBox.hidden = !chart;
      chartBox.replaceChildren();
      details.querySelector("h3").textContent = asset.title;
      const { recipe } = version;
      const inputs = recipe?.inputs?.map(({ title, version: number }) => `${title} (version ${number})`).join(", ");
      details.querySelector(".table-origin").textContent = [
        `Version ${version.number}`, dateTime(version.created), inputs && `made from ${inputs}`, asset.license,
      ].filter(Boolean).join(" · ");
      const sql = details.querySelector(".table-sql");
      sql.hidden = !recipe?.sql;
      sql.querySelector("pre").textContent = recipe?.sql ?? "";
      details.querySelector("#show-table").onclick = () => showOnGlobe(asset, version);
      list.hidden = true;
      details.hidden = false;
      element.scrollTop = 0;
      back.focus();
      if (chart) {
        drawChart(chartBox, chart, { size: "large" });
      }
      table.open(version.reference);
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
      closeTable();
      cards.querySelector("button")?.focus();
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
      return card;
    }

    return {
      load: () => update("assets"),
      // Opens the table that a reference such as 3f0c1a2b_v1 means, with a chart of it if there is one.
      async open(reference, chart = null) {
        await update("assets");
        const asset = known.find(({ versions }) => versions.some((version) => version.reference === reference));
        if (asset) {
          openTable(asset, asset.versions.find((version) => version.reference === reference), chart);
        } else if (!message.textContent) {
          message.textContent = "This table is no longer here. It may be in the trash.";
        }
      },
    };
  }

  return { createAssetPanel };
})();
