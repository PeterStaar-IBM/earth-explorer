// The Library view: documents, such as web pages that were read and converted with Docling.
const { createLibraryPanel, tableName } = (() => {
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

  // Shows Docling's HTML in a shadow root, so that its styles stay its own. The backend removed scripts, handlers and
  // images from elsewhere, and the page's Content-Security-Policy would block them anyway. Links open in the browser.
  function showDocument(box, html) {
    const shadow = box.shadowRoot ?? box.attachShadow({ mode: "open" });
    const parsed = new DOMParser().parseFromString(html, "text/html");
    const page = document.createElement("div");
    page.className = "docling-page";
    page.append(...parsed.body.childNodes);
    const styles = [...parsed.querySelectorAll("style")];
    const own = document.createElement("style");
    own.textContent = ":host { display: block; } .docling-page { max-width: 820px; margin: 0 auto; padding: 1.5rem 2rem; "
      + "color: #222; font-family: Arial, sans-serif; line-height: 1.6; } table { border-collapse: collapse; } "
      + "td, th { border: 1px solid #ccc; padding: 0.25rem 0.5rem; vertical-align: top; }";
    // Docling styles html and body, which a shadow root does not have.
    for (const style of styles) {
      style.textContent = style.textContent.replace(/(^|[},\s])(html|body)(?=\s*[{,])/g, "$1.docling-page");
    }
    shadow.replaceChildren(...styles, own, page);
  }

  function createLibraryPanel({ element, call, onOpenTable, onOpenSession }) {
    const list = element.querySelector("#document-list");
    const cards = element.querySelector(".card-list");
    const details = element.querySelector("#document-details");
    const back = details.querySelector("#close-document");
    const frame = details.querySelector(".document-frame");
    const addButton = element.querySelector("#add-document");
    const addForm = element.querySelector("#add-document-form");
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    let latest = 0;
    let known = [];

    async function update(method, ...args) {
      const current = ++latest;
      closeDocument();
      message.textContent = method === "addDocument" ? "Reading the page and converting it with Docling…" : "Loading the library…";
      try {
        const { directory, assets, reference } = await call(method, ...args);
        if (current !== latest) {
          return null;
        }
        known = assets;
        cards.replaceChildren(...assets.map(drawDocument));
        const bytes = assets.flatMap(({ versions }) => versions).reduce((sum, version) => sum + version.bytes, 0);
        message.textContent = assets.length ? "" : "No documents yet. Add a web page, or ask a chat model to read one.";
        file.textContent = `${count(assets.length, "document")}, ${formatSize(bytes)}. Saved in ${directory}`;
        return reference ?? null;
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
        return null;
      }
    }

    function closeDocument() {
      details.hidden = true;
      list.hidden = false;
      frame.shadowRoot?.replaceChildren();
    }

    function sourceLink(asset) {
      const url = asset.origin?.url;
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
        const { html, tables } = await call("viewDocument", version.reference);
        if (current !== latest) {
          return;
        }
        message.textContent = "";
        details.querySelector("h3").textContent = asset.title;
        details.querySelector(".document-origin").replaceChildren(
          sourceLink(asset), ` · read ${dateTime(version.created)} · version ${version.number} · ${formatSize(version.bytes)}`,
        );
        const tableBox = details.querySelector(".document-tables");
        tableBox.hidden = !tables.length;
        tableBox.querySelector("summary").textContent = `${count(tables.length, "table")}: save one as a table to query it, chart it or edit it`;
        tableBox.querySelector(".document-table-list").replaceChildren(...tables.map((table) => drawTable(asset, version, table)));
        showDocument(frame, html);
        frame.scrollTop = 0;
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
      cards.querySelector("button")?.focus();
    });

    function drawVersion(asset, version) {
      const row = create("div", "asset-version");
      const users = asset.sessions.filter(({ versions }) => versions.includes(version.number));
      const actions = create("span", "server-actions");
      const open = button("Open", "text-button", () => openDocument(asset, version));
      const remove = button("Delete", "text-button", () => {
        const warning = users.length
          ? `${count(users.length, "session")} used it. Move it to the trash?` : "Move it to the trash?";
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
        create("span", "model-detail", `${dateTime(version.created)} · ${count(version.tables ?? 0, "table")} · ${formatSize(version.bytes)}`),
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
      return card;
    }

    // Opens the document that a reference such as 3f0c1a2b_v1 means.
    async function open(reference) {
      await update("library");
      const asset = known.find(({ versions }) => versions.some((version) => version.reference === reference));
      if (asset) {
        await openDocument(asset, asset.versions.find((version) => version.reference === reference));
      } else if (!message.textContent) {
        message.textContent = "This document is no longer here. It may be in the trash.";
      }
    }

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
      const reference = await update("addDocument", addForm.elements.url.value.trim());
      submit.disabled = false;
      if (reference) {
        addForm.hidden = true;
        addForm.reset();
        await open(reference);
      }
    });

    return { load: () => update("library"), open };
  }

  return { createLibraryPanel, tableName };
})();

if (typeof module !== "undefined") {
  module.exports = { tableName };
}
