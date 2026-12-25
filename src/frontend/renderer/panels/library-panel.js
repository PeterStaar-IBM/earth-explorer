// The Library view: documents, such as web pages that were read and converted with Docling.
const { createLibraryPanel, tableName, viewerAddress, groupOf, documentLine } = (() => {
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

  // A short name for a table: its caption, or the names of its first columns.
  function tableName(document, table) {
    if (table.caption) {
      return table.caption.slice(0, 120);
    }
    const header = table.header.filter((name) => name && !/^\d+$/.test(name)).slice(0, 3).join(", ");
    return header ? `${document} — ${header}`.slice(0, 120) : `${document} — table ${table.table}`;
  }

  const VIEWER = "doclang-viewer://viewer";
  const VIEWER_TIMEOUT_MS = 15_000;
  // The viewer in the app's colours.
  const VIEWER_STYLE = {
    "--bg": "#05070d", "--panel": "#0a101f", "--placeholder-bg": "#0a1733", "--markup-bg": "#0a101f",
    "--border": "#28324a", "--text": "#ebf2ff", "--muted": "#9cb1d4", "--accent": "#4fc3ff",
  };

  // A document with page images opens side by side with them; one without, such as a web page, for reading.
  // Once someone changes the panes in the viewer, the viewer keeps their choice.
  function viewerAddress(pages) {
    const options = new URLSearchParams({
      source: "embed", header: "hide", editing: "never", demo: "never",
      panes: pages > 0 ? "original,preview" : "preview", preview: "flowing",
    });
    return `${VIEWER}/index.html?${options}`;
  }

  function bytesOf(base64) {
    const text = atob(base64);
    const bytes = new Uint8Array(text.length);
    for (let index = 0; index < text.length; index += 1) {
      bytes[index] = text.charCodeAt(index);
    }
    return bytes.buffer;
  }

  // Loads the viewer in the frame, and opens the file in it once it answers. Returns a function that stops waiting.
  function showInViewer(frame, { name, data, pages }, onError) {
    let ping = null;
    // Pinged only once the viewer has loaded: before that, the frame holds a blank page of the app's own origin.
    const start = () => {
      clearInterval(ping);
      ping = setInterval(() => frame.contentWindow?.postMessage({ type: "doclang-viewer:ping" }, VIEWER), 250);
    };
    const stop = () => {
      frame.removeEventListener("load", start);
      clearInterval(ping);
      clearTimeout(timeout);
      window.removeEventListener("message", listen);
    };
    const listen = (event) => {
      if (event.source !== frame.contentWindow || event.origin !== VIEWER || event.data?.type !== "doclang-viewer:ready") {
        return;
      }
      stop();
      const buffer = bytesOf(data);
      frame.contentWindow.postMessage({ type: "doclang-viewer:configure", theme: "dark", style: VIEWER_STYLE }, VIEWER);
      frame.contentWindow.postMessage({ type: "doclang-viewer:open", name, buffer }, VIEWER, [buffer]);
    };
    const timeout = setTimeout(() => {
      stop();
      onError(new Error("The DocLang viewer did not start. Run npm run setup to fetch it."));
    }, VIEWER_TIMEOUT_MS);
    window.addEventListener("message", listen);
    frame.addEventListener("load", start);
    frame.src = viewerAddress(pages);
    return stop;
  }

  // ~ for the home folder.
  const homePath = (path, home) => (home && path.startsWith(`${home}/`) ? `~${path.slice(home.length)}` : path);

  // The group of a document in the list: the folder of its file, the web pages, or the other documents.
  function groupOf(asset) {
    const path = asset.origin?.path;
    if (path) {
      const folder = path.slice(0, path.lastIndexOf("/")) || "/";
      return { key: `folder:${folder}`, folder };
    }
    return asset.origin?.url ? { key: "web", name: "Web pages" } : { key: "other", name: "Other documents" };
  }

  // The line under the title: the file or address, the pages, the tables and the size of the current version.
  function documentLine(asset) {
    const current = asset.versions.at(-1);
    const source = asset.origin?.path ? asset.origin.path.slice(asset.origin.path.lastIndexOf("/") + 1)
      : (asset.origin?.url ?? "").replace(/^https?:\/\//, "");
    return [source, current.pages ? count(current.pages, "page") : null, current.tables ? count(current.tables, "table") : null,
      formatSize(current.bytes)].filter(Boolean).join(" · ");
  }

  function createLibraryPanel({ element, call, onOpenCollection, onOpenTable, onOpenSession, onAddFiles, home = () => "" }) {
    const list = element.querySelector("#document-list");
    const cards = element.querySelector(".card-list");
    const details = element.querySelector("#document-details");
    const back = details.querySelector("#close-document");
    const frame = details.querySelector(".document-viewer");
    let stopViewer = () => {};
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    const summary = element.querySelector(".library-summary");
    const filterBox = element.querySelector("#library-filter");
    // The text that the list is filtered by.
    let query = "";
    // The groups of the list as it is drawn, and the groups that you closed, which stay closed.
    const groups = new Map();
    const closedGroups = new Set();
    let latest = 0;
    // The list behind an open document may be older than it: it is loaded again when you go back to it.
    let stale = true;
    // Only the members of a collection, when one is chosen: { id, name }.
    let filtered = null;
    const filter = create("p", "model-detail collection-filter");
    filter.hidden = true;
    cards.before(filter);
    const listDocuments = () => update("library", null, filtered?.id.slice(0, 8), query);
    const pager = createListPager(cards, { onMore: (cursor) => more(cursor), onRefresh: () => listDocuments() });

    // Loads the first page of the list, or does something that answers with it.
    async function update(method, ...args) {
      const current = ++latest;
      closeDocument();
      closeMenu();
      message.textContent = "Loading the library…";
      try {
        const page = await call(method, ...args);
        if (current !== latest) {
          return null;
        }
        stale = false;
        // Another action answers with the whole list.
        filtered = page.collection ?? null;
        filter.hidden = !filtered;
        filter.replaceChildren(...(filtered ? [`Only the collection “${filtered.name}” · `,
          button("Open it", "text-button", () => onOpenCollection(filtered)), " · ",
          button("Show all", "text-button", () => {
            filtered = null;
            listDocuments();
          })] : []));
        groups.clear();
        cards.replaceChildren();
        page.assets.forEach(placeDocument);
        pager.update(page, true);
        message.textContent = page.assets.length ? "" : query ? `No documents match “${query}”.`
          : "No documents yet. Type /library add with a file, a folder or a web address in the chat, or drop files here.";
        summary.textContent = `${count(page.total, "document")} · ${formatSize(page.bytes)}`;
        file.textContent = `Saved in ${page.directory}`;
        return page;
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
        return null;
      }
    }

    async function more(cursor) {
      const current = ++latest;
      try {
        const page = await call("library", cursor, filtered?.id.slice(0, 8), query);
        if (current === latest) {
          page.assets.forEach(placeDocument);
          pager.update(page, false);
        }
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
      }
    }

    function closeDocument() {
      details.hidden = true;
      list.hidden = false;
      stopViewer();
    }

    function sourceLink(asset) {
      const url = asset.origin?.url;
      const path = asset.origin?.path;
      if (path) {
        // The path of a file: the app shows it, and the main process opens its folder.
        const latest = asset.versions.at(-1);
        return create("span", "", create("span", "source-path", path), " ", button("Show in folder", "text-button", () =>
          call("showSource", latest.reference).catch((error) => {
            message.textContent = error.message;
          })));
      }
      if (!url) {
        return create("span", "", "");
      }
      const link = create("a", "source-link", url);
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      return link;
    }

    function drawTable(asset, version, table) {
      const row = create("div", "asset-version");
      const name = tableName(asset.title, table);
      const header = table.header.filter(Boolean).slice(0, 6).join(" · ");
      const actions = create("span", "server-actions");
      const save = button("Save as table", "text-button", () => {
        const input = create("input", "");
        input.type = "text";
        input.value = name;
        input.maxLength = 200;
        input.setAttribute("aria-label", "Name of the table");
        const confirm = button("Save", "", async () => {
          confirm.disabled = true;
          message.textContent = "Saving the table…";
          try {
            const { reference } = await call("documentTable", version.reference, table.table, input.value);
            message.textContent = "";
            onOpenTable(reference);
          } catch (error) {
            message.textContent = error.message;
            confirm.disabled = false;
          }
        });
        input.addEventListener("keydown", (event) => {
          if (event.key === "Enter") {
            confirm.click();
          } else if (event.key === "Escape") {
            actions.replaceChildren(save);
            save.focus();
          }
        });
        actions.replaceChildren(input, confirm, button("Cancel", "text-button", () => {
          actions.replaceChildren(save);
          save.focus();
        }));
        input.select();
      });
      actions.append(save);
      row.append(
        create("span", "", `Table ${table.table}`),
        create("span", "model-detail", `${count(table.rows, "row")} · ${count(table.columns, "column")}${table.caption ? ` · ${table.caption}` : ""}${header ? ` · ${header}` : ""}`),
        actions,
      );
      return row;
    }

    async function openDocument(asset, version) {
      message.textContent = "Opening the document…";
      const current = ++latest;
      try {
        const { name, data, pages, tables } = await call("viewDocument", version.reference);
        if (current !== latest) {
          return;
        }
        message.textContent = "";
        details.querySelector("h3").textContent = asset.title;
        details.querySelector(".document-origin").replaceChildren(
          sourceLink(asset), ` · read ${dateTime(version.created)} · version ${version.number} · ${formatSize(version.bytes)}`,
          pages ? ` · ${count(pages, "page")}` : "",
        );
        const tableBox = details.querySelector(".document-tables");
        tableBox.hidden = !tables.length;
        tableBox.querySelector("summary").textContent = `${count(tables.length, "table")}: save one as a table to query it, chart it or edit it`;
        tableBox.querySelector(".document-table-list").replaceChildren(...tables.map((table) => drawTable(asset, version, table)));
        stopViewer();
        stopViewer = showInViewer(frame, { name, data, pages }, (error) => {
          message.textContent = error.message;
        });
        list.hidden = true;
        details.hidden = false;
        element.scrollTop = 0;
        back.focus();
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
      }
    }

    back.addEventListener("click", () => {
      closeDocument();
      if (stale) {
        listDocuments();
      } else {
        cards.querySelector("button")?.focus();
      }
    });

    function drawVersion(asset, version) {
      const row = create("div", "asset-version");
      const users = asset.sessions.filter(({ versions }) => versions.includes(version.number));
      const actions = create("span", "server-actions");
      const open = button("Open", "text-button", () => openDocument(asset, version));
      const remove = button("Delete", "text-button", () => {
        const inCollections = asset.collections.length
          ? ` It stays in ${count(asset.collections.length, "collection")}, shown as in the trash.` : "";
        const warning = `${users.length ? `${count(users.length, "session")} used it. ` : ""}Move it to the trash?${inCollections}`;
        const keep = button("Keep", "text-button", () => {
          actions.replaceChildren(open, remove);
          remove.focus();
        });
        actions.replaceChildren(create("span", "model-detail", warning), keep,
          button("Move to trash", "text-button danger", async () => {
            try {
              await call("deleteDocument", asset.id, version.number);
              await listDocuments();
            } catch (error) {
              message.textContent = error.message;
            }
          }));
        keep.focus();
      });
      actions.append(open, remove);
      row.append(
        create("span", "", `Version ${version.number}`),
        create("span", "model-detail", [dateTime(version.created), version.pages ? count(version.pages, "page") : null,
          count(version.tables ?? 0, "table"), formatSize(version.bytes)].filter(Boolean).join(" · ")),
        actions,
      );
      return row;
    }

    // Adds a document to its group, and the group to the list if it is new.
    function placeDocument(asset) {
      const { key, folder, name } = groupOf(asset);
      let group = groups.get(key);
      if (!group) {
        group = drawGroup(key, folder, name, asset);
        groups.set(key, group);
        cards.append(group.element);
      }
      group.rows.append(drawDocument(asset));
      group.size += 1;
      group.counter.textContent = count(group.size, "document");
    }

    // A folder once, as a heading that opens and closes, with the documents from it below.
    function drawGroup(key, folder, name, first) {
      const element = create("section", "document-group");
      const rows = create("div", "document-rows");
      const counter = create("span", "model-detail group-count", "");
      const shown = folder ? homePath(folder, home()) : name;
      const parent = folder ? shown.slice(0, shown.lastIndexOf("/")) : "";
      const toggle = button("", "group-toggle", () => {
        const open = rows.hidden;
        rows.hidden = !open;
        toggle.setAttribute("aria-expanded", String(open));
        (open ? closedGroups.delete(key) : closedGroups.add(key));
      });
      toggle.append(create("span", "group-arrow", ""), create("strong", "", folder ? shown.slice(shown.lastIndexOf("/") + 1) || "/" : name),
        ...(parent ? [create("span", "model-detail group-path", parent)] : []), counter);
      toggle.title = folder ?? name;
      rows.hidden = closedGroups.has(key);
      toggle.setAttribute("aria-expanded", String(!rows.hidden));
      const header = create("header", "group-header", toggle);
      if (folder) {
        header.append(button("Show in folder", "text-button", () => showSource(first)));
      }
      element.append(header, rows);
      return { element, rows, counter, size: 0 };
    }

    function showSource(asset) {
      call("showSource", asset.versions.at(-1).reference).catch((error) => {
        message.textContent = error.message;
      });
    }

    // One row: the title, one line with the file, pages, tables and size, the collections, and a menu with the rest.
    // Below the row, what the menu shows: the versions, the sessions, a collection to add it to, or the trash.
    function drawDocument(asset) {
      const current = asset.versions.at(-1);
      const row = create("article", "document-row");
      const title = button(asset.title, "document-title", () => openDocument(asset, current));
      const line = create("div", "model-detail document-line", documentLine(asset));
      if (current.number > 1) {
        line.append(" · ", create("span", "document-version", `v${current.number}`));
      }
      const chips = create("div", "document-chips",
        ...asset.collections.map((collection) => button(collection.name, "collection-chip", () => onOpenCollection(collection))));
      const more = button("⋯", "row-menu-button", () => openMenu(asset, row, more));
      more.setAttribute("aria-label", `More for “${asset.title}”`);
      more.setAttribute("aria-haspopup", "menu");
      const extra = create("div", "document-extra");
      extra.hidden = true;
      row.append(create("div", "document-main", title, line), chips, more, extra);
      row.extra = extra;
      // A click on the row, but not on one of its buttons, opens the document.
      row.addEventListener("click", (event) => {
        if (!event.target.closest("button, a, input, .document-extra")) {
          title.click();
        }
      });
      return row;
    }

    // Shows something below a row, with Close.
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

    function sessionLinks(asset) {
      return create("p", "model-detail", "Used in: ", ...asset.sessions.flatMap((session, index) => [
        index ? ", " : "", button(session.summary ?? session.started, "text-button", () => onOpenSession(session)),
      ]));
    }

    function confirmTrash(asset, row) {
      const versions = asset.versions.length;
      const inCollections = asset.collections.length
        ? ` It stays in ${count(asset.collections.length, "collection")}, shown as in the trash.` : "";
      const used = asset.sessions.length ? `${count(asset.sessions.length, "session")} used it. ` : "";
      const move = button("Move to the trash", "danger", async () => {
        move.disabled = true;
        try {
          await call("deleteDocuments", { ids: [asset.id] });
          await listDocuments();
        } catch (error) {
          move.disabled = false;
          message.textContent = error.message;
        }
      });
      const keep = showExtra(row, create("p", "", `${used}Move ${versions > 1 ? `all ${versions} versions` : "it"} to the trash?`
        + `${inCollections} The file on your disk stays as it is.`));
      keep.textContent = "Keep";
      keep.after(move);
      move.focus();
    }

    // The menu of a row. It closes when you choose, click elsewhere, press Escape or scroll.
    const menu = create("div", "row-menu");
    menu.popover = "auto";
    menu.setAttribute("role", "menu");
    element.append(menu);
    const closeMenu = () => {
      if (menu.matches(":popover-open")) {
        menu.hidePopover();
      }
    };
    element.addEventListener("scroll", closeMenu);
    menu.addEventListener("keydown", (event) => {
      const items = [...menu.querySelectorAll("button")];
      const at = items.indexOf(document.activeElement);
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        items[(at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
      }
    });

    function openMenu(asset, row, anchor) {
      const current = asset.versions.at(-1);
      const item = (text, action, className = "") => {
        const node = button(text, `row-menu-item ${className}`.trim(), () => {
          closeMenu();
          action();
        });
        node.setAttribute("role", "menuitem");
        return node;
      };
      const items = [item("Open", () => openDocument(asset, current))];
      if (asset.origin?.path) {
        items.push(item("Show in folder", () => showSource(asset)));
      } else if (/^https?:\/\//.test(asset.origin?.url ?? "")) {
        items.push(item("Open the web page", () => window.open(asset.origin.url, "_blank", "noopener")));
      }
      items.push(item("Add to a collection…", () => {
        const line = collectionChips(asset, {
          call, onOpen: onOpenCollection, onChanged: () => listDocuments(),
          onError: (error) => { message.textContent = error.message; },
        });
        showExtra(row, line);
        line.startAdding();
      }));
      if (asset.versions.length > 1) {
        items.push(item(`Versions (${asset.versions.length})…`, () =>
          showExtra(row, ...[...asset.versions].reverse().map((version) => drawVersion(asset, version)))));
      }
      if (asset.sessions.length) {
        items.push(item(`Used in ${count(asset.sessions.length, "session")}…`, () => showExtra(row, sessionLinks(asset))));
      }
      items.push(item(`Copy the ID (${asset.id.slice(0, 8)})`, () => navigator.clipboard.writeText(asset.id.slice(0, 8))
        .then(() => { message.textContent = `Copied ${asset.id.slice(0, 8)}.`; })
        .catch((error) => { message.textContent = error.message; })));
      items.push(create("hr", ""), item("Move to the trash…", () => confirmTrash(asset, row), "danger"));
      menu.replaceChildren(...items);
      const box = anchor.getBoundingClientRect();
      menu.showPopover();
      const height = menu.offsetHeight;
      menu.style.left = `${Math.max(8, box.right - menu.offsetWidth)}px`;
      menu.style.top = `${box.bottom + 4 + height > window.innerHeight ? Math.max(8, box.top - height - 4) : box.bottom + 4}px`;
      items[0].focus();
    }

    // Opens the document that a reference such as 3f0c1a2b_v1 means.
    // Opens the document that a reference means. It doesn't need the list.
    async function open(reference) {
      const current = ++latest;
      message.textContent = "Opening the document…";
      try {
        const { asset, version } = await call("documentByReference", reference);
        if (current === latest) {
          stale = true;
          await openDocument(asset, version);
        }
      } catch (error) {
        if (current === latest) {
          closeDocument();
          message.textContent = error.message;
        }
      }
    }

    // Files and folders dropped on the Library.
    const hasFiles = (event) => [...(event.dataTransfer?.types ?? [])].includes("Files");
    element.addEventListener("dragover", (event) => {
      if (hasFiles(event)) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
        element.classList.add("dropping");
      }
    });
    element.addEventListener("dragleave", (event) => {
      if (!element.contains(event.relatedTarget)) {
        element.classList.remove("dropping");
      }
    });
    element.addEventListener("drop", (event) => {
      element.classList.remove("dropping");
      if (!hasFiles(event)) {
        return;
      }
      event.preventDefault();
      const paths = [...event.dataTransfer.files].map((dropped) => window.earthExplorer.pathForFile(dropped)).filter(Boolean);
      if (paths.length) {
        onAddFiles({ sources: paths });
      }
    });

    // The filter: the list again a moment after you stop typing. Escape empties it.
    let typing = null;
    filterBox.addEventListener("input", () => {
      clearTimeout(typing);
      typing = setTimeout(() => {
        query = filterBox.value.trim();
        listDocuments();
      }, 250);
    });
    filterBox.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && filterBox.value) {
        event.preventDefault();
        filterBox.value = "";
        clearTimeout(typing);
        query = "";
        listDocuments();
      }
    });

    // The whole library, or only the members of a collection.
    function load(collection = null) {
      filtered = collection;
      return listDocuments();
    }

    // The list again, with the same filter, after a change such as a job that added documents. An open document
    // stays open: its list is loaded again when you go back to it.
    function refresh() {
      if (!details.hidden) {
        stale = true;
        return Promise.resolve();
      }
      return listDocuments();
    }

    return { load, open, refresh };
  }

  return { createLibraryPanel, tableName, viewerAddress, groupOf, documentLine };
})();

if (typeof module !== "undefined") {
  module.exports = { tableName, viewerAddress, groupOf, documentLine };
}
