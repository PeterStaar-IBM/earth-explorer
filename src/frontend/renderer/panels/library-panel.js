// The Library view: documents, such as web pages that were read and converted with Docling.
const { createLibraryPanel, tableName, viewerAddress } = (() => {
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

  function createLibraryPanel({ element, call, onOpenCollection, onOpenTable, onOpenSession, onAddFiles }) {
    const list = element.querySelector("#document-list");
    const cards = element.querySelector(".card-list");
    const details = element.querySelector("#document-details");
    const back = details.querySelector("#close-document");
    const frame = details.querySelector(".document-viewer");
    let stopViewer = () => {};
    const addButton = element.querySelector("#add-document");
    const addForm = element.querySelector("#add-document-form");
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    let latest = 0;
    // The list behind an open document may be older than it: it is loaded again when you go back to it.
    let stale = true;
    // Only the members of a collection, when one is chosen: { id, name }.
    let filtered = null;
    const filter = create("p", "model-detail collection-filter");
    filter.hidden = true;
    cards.before(filter);
    const listDocuments = () => update("library", null, filtered?.id.slice(0, 8));
    const pager = createListPager(cards, { onMore: (cursor) => more(cursor), onRefresh: () => listDocuments() });

    // Loads the first page of the list, or does something that answers with it.
    async function update(method, ...args) {
      const current = ++latest;
      closeDocument();
      message.textContent = method === "addDocument" ? "Reading the page and converting it with Docling…" : "Loading the library…";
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
        cards.replaceChildren(...page.assets.map(drawDocument));
        pager.update(page, true);
        message.textContent = page.assets.length ? "" : "No documents yet. Add a web page, or ask a chat model to read one.";
        file.textContent = `${count(page.total, "document")}, ${formatSize(page.bytes)}. Saved in ${page.directory}`;
        return page.reference ?? null;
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
        const page = await call("library", cursor, filtered?.id.slice(0, 8));
        if (current === latest) {
          cards.append(...page.assets.map(drawDocument));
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
          button("Move to trash", "text-button danger", () => update("deleteDocument", asset.id, version.number)));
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

    function drawDocument(asset) {
      const card = create("section", "server");
      card.append(
        create("header", "server-title", create("h3", "", asset.title), create("code", "model-detail", asset.id)),
        create("p", "model-detail", sourceLink(asset)),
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
        call, onOpen: onOpenCollection, onChanged: () => listDocuments(),
        onError: (error) => { message.textContent = error.message; },
      }));
      return card;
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

    element.querySelector("#add-files").addEventListener("click", async () => {
      try {
        const paths = await call("pickFiles");
        if (paths.length) {
          onAddFiles({ sources: paths });
        }
      } catch (error) {
        message.textContent = error.message;
      }
    });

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

    addButton.addEventListener("click", () => {
      closeDocument();
      addForm.hidden = false;
      addForm.elements.url.focus();
    });
    element.querySelector("#cancel-add-document").addEventListener("click", () => {
      addForm.hidden = true;
      addForm.reset();
    });
    addForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = addForm.querySelector("button[type=submit]");
      submit.disabled = true;
      // Several addresses: a job, as with files.
      const addresses = addForm.elements.url.value.split(/\s+/).filter(Boolean);
      if (addresses.length > 1) {
        submit.disabled = false;
        addForm.hidden = true;
        addForm.reset();
        onAddFiles({ sources: addresses });
        return;
      }
      const reference = await update("addDocument", addresses[0] ?? "");
      submit.disabled = false;
      if (reference) {
        addForm.hidden = true;
        addForm.reset();
        await open(reference);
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

  return { createLibraryPanel, tableName, viewerAddress };
})();

if (typeof module !== "undefined") {
  module.exports = { tableName, viewerAddress };
}
