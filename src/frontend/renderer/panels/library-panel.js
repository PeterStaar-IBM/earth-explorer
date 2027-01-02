// The Library view: documents, such as web pages that were read and converted with Docling.
const { createLibraryPanel, libraryScreen, createPartState, contentsList, tableName, viewerAddress, documentLine, formatLabel, madeWith, editedLine, versionToOpen, versionLabel, madeLine, metadataChanges, METADATA_FIELDS, bibtex, authorName, affiliationsOf } = (() => {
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

  // The viewer's panes for each choice above the document. A document with page images opens on its pages; one
  // without, such as a web page, has only its text.
  const PANES = { pages: "original", text: "preview", both: "original,preview" };
  function viewerAddress(pages, show = "pages") {
    const options = new URLSearchParams({
      source: "embed", header: "hide", editing: "never", demo: "never",
      panes: pages > 0 ? PANES[show] ?? PANES.pages : PANES.text, preview: "flowing",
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

  // Loads the viewer in the frame, and opens the file in it once it answers, then calls onReady with the version of its
  // API. Returns a function that stops waiting.
  function showInViewer(frame, { name, data, pages }, show, onError, onReady = () => {}) {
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
      onReady(event.data.api ?? 1);
    };
    const timeout = setTimeout(() => {
      stop();
      onError(new Error("The DocLang viewer did not start. Run npm run setup to fetch it."));
    }, VIEWER_TIMEOUT_MS);
    window.addEventListener("message", listen);
    frame.addEventListener("load", start);
    frame.src = viewerAddress(pages, show);
    return stop;
  }

  // The line under the title: the file or address, the pages, the tables and the size of the current version.
  function documentLine(asset) {
    const current = asset.versions.at(-1);
    const source = asset.origin?.type === "analysis" ? "written by a job" : asset.origin?.path ? asset.origin.path.slice(asset.origin.path.lastIndexOf("/") + 1)
      : (asset.origin?.url ?? "").replace(/^https?:\/\//, "");
    return [source, current.pages ? count(current.pages, "page") : null, current.tables ? count(current.tables, "table") : null,
      formatSize(current.bytes)].filter(Boolean).join(" · ");
  }

  // How a version was made (plan of Docling's models, §3.6): the pipeline, the model and engine, and Docling's version.
  // The model's repository and revision go in the tooltip.
  // Of a version that a job or a decision made from an earlier one (document_edits.py): what is new in it.
  const EDITS = { describe_pictures: "descriptions of pictures", describe_tables: "descriptions of tables", classify_pictures: "classes of pictures", locate_map: "places of a map", locate_maps: "places of maps", read_charts: "numbers of charts", read_chart: "numbers of a chart", save_materials: "materials", repair_headings: "other levels of headings",
    undo: "changes undone", accept: "accepted changes" };
  function editedLine({ edited }) {
    return edited ? `Version ${edited.from_version} with ${EDITS[edited.by] ?? "changes"}${edited.job ? `, job #${edited.job}` : ""}` : null;
  }

  // A link to a document opens its newest version: a job names the one that it read, and may have saved a newer one
  // since. exact: the version was chosen by its number.
  const versionToOpen = ({ asset, version }, exact) => (exact ? version : asset.versions.at(-1));

  // A version in the menu of the open document: "version 2 (latest) · descriptions of pictures, job #16".
  function versionLabel(asset, version) {
    const { edited } = version;
    const latest = version.number === asset.versions.at(-1).number ? " (latest)" : "";
    return `version ${version.number}${latest}${edited ? ` · ${EDITS[edited.by] ?? "changes"}${edited.job ? `, job #${edited.job}` : ""}` : ""}`;
  }

  function madeWith(conversion) {
    if (!conversion) {
      return { text: "", title: "" };
    }
    const engine = conversion.engine === "mlx" ? "MLX" : conversion.engine === "transformers" ? "transformers" : null;
    const how = {
      vlm: `${conversion.model ?? "a vision-language model"} (VLM${engine ? `, ${engine}` : ""}${engine && conversion.engine_version ? ` ${conversion.engine_version}` : ""})`,
      standard: "Standard pipeline (layout, tables and OCR)",
      simple: "Docling",
      import: "Kept as DocLang",
    }[conversion.pipeline] ?? (conversion.converter === "service" ? "Docling Serve, pipeline unknown" : "Pipeline unknown");
    const requested = conversion.reported === "request" ? ", as requested" : "";
    const text = `${how}${requested}${conversion.docling && conversion.pipeline !== "import" ? ` · Docling ${conversion.docling}` : ""}`;
    const title = conversion.model_repo
      ? `${conversion.model_repo}${conversion.model_revision ? ` at ${conversion.model_revision.slice(0, 12)}` : ", revision unknown"}` : "";
    return { text, title };
  }

  // What a row shows when its document has no page images, such as a web page: its format, such as HTML.
  const FORMAT_LABELS = {
    asciidoc: "ADOC", calendar: "ICS", email: "EML", latex: "TEX", mediawiki: "WIKI", mhtml: "HTML", xml_jats: "XML",
    xml_uspto: "XML", image: "IMG",
  };
  const formatLabel = (asset) => {
    const format = (asset.versions.at(-1).format ?? "").toLowerCase();
    return FORMAT_LABELS[format] ?? (format.slice(0, 4).toUpperCase() || "DOC");
  };

  // The metadata of a document (document_metadata.py, in the same order): its field, its name, and its kind: a
  // text, a long text, a year, a list, written with semicolons, a list with one item on each line, a choice, or the
  // authors. What a BibTeX entry needs, and the references.
  const ENTRY_TYPES = ["article", "book", "inbook", "incollection", "inproceedings", "proceedings", "phdthesis",
    "mastersthesis", "techreport", "manual", "unpublished", "misc"];
  const METADATA_FIELDS = [
    ["title", "Title", "text"], ["entry_type", "Reference type", "choice"],
    ["document_type", "Type of document", "text"], ["subtitle", "Subtitle", "text"],
    ["authors", "Authors", "authors"], ["editors", "Editors", "list"], ["year", "Year", "year"], ["month", "Month", "text"],
    ["journal", "Journal", "text"], ["booktitle", "Book or proceedings", "text"], ["publisher", "Publisher", "text"],
    ["address", "Place", "text"], ["volume", "Volume", "text"], ["number", "Number", "text"],
    ["pages", "Page range", "text"], ["edition", "Edition", "text"], ["series", "Series", "text"],
    ["institution", "Institution", "text"], ["school", "University", "text"], ["organization", "Organization", "text"],
    ["doi", "DOI", "text"], ["url", "URL", "text"], ["isbn", "ISBN", "text"], ["issn", "ISSN", "text"],
    ["summary", "Summary", "long"], ["keywords", "Keywords", "list"], ["language", "Language", "text"],
    ["note", "Note", "long"], ["references", "References", "lines"],
  ];

  // An author (document_metadata.py), as PubMed has them: { last_name, first_name, orcid, affiliations,
  // equal_contribution, corresponding }. "Anna Müller".
  const authorName = (author) => [author.first_name, author.last_name].filter(Boolean).join(" ");

  // The affiliations of all authors, each once and numbered in the order they first come, and for each author the
  // numbers of theirs.
  function affiliationsOf(authors = []) {
    const affiliations = [];
    const numbers = authors.map((author) => (author.affiliations ?? []).map((text) => {
      if (!affiliations.includes(text)) {
        affiliations.push(text);
      }
      return affiliations.indexOf(text) + 1;
    }));
    return { affiliations, numbers };
  }

  // An author as the form and the backend have them: without empty parts.
  function cleanAuthor(author) {
    const clean = {};
    for (const key of ["last_name", "first_name", "orcid"]) {
      const text = (author[key] ?? "").replace(/\s+/g, " ").trim();
      if (text) {
        clean[key] = text;
      }
    }
    const affiliations = [...new Set((author.affiliations ?? []).map((text) => text.replace(/\s+/g, " ").trim()).filter(Boolean))];
    if (affiliations.length) {
      clean.affiliations = affiliations;
    }
    for (const key of ["equal_contribution", "corresponding"]) {
      if (author[key]) {
        clean[key] = true;
      }
    }
    return clean;
  }

  // A BibTeX entry of a document from its title and metadata. The key is the first author's last name, the year
  // and the first word of the title, such as smith2006lekhwair.
  function bibtex(title, metadata = {}) {
    const plain = (text) => (text ?? "").normalize("NFKD").replace(/[^A-Za-z0-9]/g, "").toLowerCase();
    const firstWord = (title ?? "").split(/\s+/).map(plain).find((word) => word.length > 3) ?? "";
    const key = [plain(metadata.authors?.[0]?.last_name), metadata.year ?? "", firstWord].join("") || "document";
    const escape = (text) => String(text).replace(/([&%$#_])/g, "\\$1");
    const fields = [
      ["title", [title, metadata.subtitle].filter(Boolean).join(": ")],
      ["author", metadata.authors?.map((author) => [author.last_name, author.first_name].filter(Boolean).join(", ")).join(" and ")], ["editor", metadata.editors?.join(" and ")],
      ...["year", "month", "journal", "booktitle", "publisher", "address", "volume", "number"]
        .map((field) => [field, metadata[field]]),
      ["pages", metadata.pages?.replace(/\s*[-–—]+\s*/g, "--")],
      ...["edition", "series", "institution", "school", "organization", "doi", "url", "isbn", "issn", "language"]
        .map((field) => [field, metadata[field]]),
      ["abstract", metadata.summary], ["keywords", metadata.keywords?.join(", ")], ["note", metadata.note],
    ].filter(([, value]) => value !== undefined && value !== null && value !== "");
    const width = Math.max(...fields.map(([field]) => field.length));
    return [`@${metadata.entry_type ?? "misc"}{${key},`,
      ...fields.map(([field, value]) => `  ${field.padEnd(width)} = {${field === "url" || field === "doi" ? value : escape(value)}},`),
      "}"].join("\n");
  }

  // What a form says, against what the document has: the fields to set and those to remove. An empty title gives
  // back the one in the file.
  function metadataChanges(current, written) {
    const set = {};
    const remove = [];
    for (const [field, , kind] of METADATA_FIELDS) {
      if (!(field in written)) {
        continue;
      }
      if (kind === "authors") {
        const authors = written[field].map(cleanAuthor).filter((author) => Object.keys(author).length);
        const had = (current[field] ?? []).map(cleanAuthor);
        if (!authors.length) {
          if (had.length) {
            remove.push(field);
          }
        } else if (JSON.stringify(authors) !== JSON.stringify(had)) {
          set[field] = authors;
        }
        continue;
      }
      const text = written[field].trim();
      const value = !text ? null
        : kind === "list" || kind === "lines" ? text.split(kind === "list" ? ";" : "\n").map((item) => item.trim()).filter(Boolean)
        : kind === "year" ? Number(text) : text;
      const had = current[field] ?? null;
      if (value === null) {
        if (had !== null) {
          remove.push(field);
        }
      } else if (JSON.stringify(value) !== JSON.stringify(had)) {
        set[field] = kind === "year" && !Number.isInteger(value) ? text : value;
      }
    }
    return { set, remove };
  }

  function createLibraryPanel({ element, call, onOpenCollection, onOpenTable, onShowPlaces, onOpenSession, onAddFiles }) {
    const list = element.querySelector("#document-list");
    const cards = element.querySelector(".card-list");
    const details = element.querySelector("#document-details");
    const back = details.querySelector("#close-document");
    const frame = details.querySelector(".document-viewer");
    let stopViewer = () => {};
    // The version of the viewer's API once it has the document, or 0 if it did not start.
    let viewerReady = Promise.resolve(0);
    // The document that is open, and its version, for Edit.
    let openAsset = null;
    let openVersion = null;
    const editButton = details.querySelector("#edit-document");
    // Metadata, contents, tables, pictures, materials and Details, folded next to each other below the bar: one opens at a time.
    const folds = [...details.querySelectorAll(".fold")];
    const panel = (name) => details.querySelector(`[data-panel="${name}"]`);
    function fold(name, open = null) {
      for (const each of folds) {
        const opening = each.dataset.fold === name && (open ?? each.getAttribute("aria-expanded") !== "true");
        each.setAttribute("aria-expanded", String(opening));
        panel(each.dataset.fold).hidden = !opening;
        if (opening && each.dataset.fold === "pictures") {
          drawPictures();
        }
      }
    }
    for (const each of folds) {
      each.addEventListener("click", () => fold(each.dataset.fold));
    }
    // The open document, and what the viewer shows of it: its pages, its text or both.
    let opened = null;
    // The pages, tables and pictures of the open version, for the bar and Details.
    let facts = {};
    let show = "pages";
    const showGroup = details.querySelector(".document-show");
    const showButtons = [...showGroup.querySelectorAll("button")];
    const message = element.querySelector(".page-message");
    const summary = element.querySelector(".library-summary");
    const filterBox = element.querySelector("#library-filter");
    // The text that the list is filtered by.
    let query = "";
    // The first page of each row, loaded once the row comes near the screen (detail-view.js).
    const drawPicture = createThumbnails(element, call);
    // What is drawn, for the chat, and which request may draw it: the list or one document (screen-context.js).
    const state = screenContext.createViewState({ mode: "list" });
    // The list as last drawn, with its filters, to show again after ← without loading it.
    let listShown = { mode: "list", filters: {} };
    // The list behind an open document may be older than it: it is loaded again when you go back to it.
    let stale = true;
    // Only the members of a collection, when one is chosen: { id, name }.
    let filtered = null;
    const filter = create("p", "model-detail collection-filter");
    filter.hidden = true;
    cards.before(filter);
    // Only the documents whose current version a model or a pipeline made: /library --model or --pipeline.
    let made = {};
    const madeFilter = create("p", "model-detail collection-filter");
    madeFilter.hidden = true;
    cards.before(madeFilter);
    const listDocuments = () => update("library", null, filtered?.id, query, made.model, made.pipeline);
    const pager = createListPager(cards, { onMore: (cursor) => more(cursor), onRefresh: () => listDocuments() });

    // Loads the first page of the list, or does something that answers with it.
    async function update(method, ...args) {
      const current = state.begin({ mode: "list" });
      closeDocument();
      closeMenu();
      message.textContent = "Loading the library…";
      try {
        const page = await call(method, ...args);
        if (!state.isLatest(current)) {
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
        const madeText = madeLine(made);
        madeFilter.hidden = !madeText;
        madeFilter.replaceChildren(...(madeText ? [`${madeText} · `, button("Show all", "text-button", () => {
          made = {};
          listDocuments();
        })] : []));
        cards.replaceChildren(...page.assets.map(drawDocument));
        pager.update(page, true);
        message.textContent = page.assets.length ? "" : query ? `No documents match “${query}”.`
          : "No documents yet. Type /library add with a file, a folder or a web address in the chat, or drop files here.";
        summary.textContent = `${count(page.total, "document")} · ${formatSize(page.bytes)}`;
        listShown = { mode: "list", filters: { collection_id: filtered?.id, search: query, model: made.model, pipeline: made.pipeline } };
        state.drawn(current, listShown);
        return page;
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
          state.failed(current);
        }
        return null;
      }
    }

    async function more(cursor) {
      const current = state.more();
      if (current === null) {
        return;
      }
      try {
        const page = await call("library", cursor, filtered?.id, query, made.model, made.pipeline);
        if (state.isLatest(current)) {
          cards.append(...page.assets.map(drawDocument));
          pager.update(page, false);
        }
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
        }
      }
    }

    function closeDocument() {
      closePart();
      details.hidden = true;
      list.hidden = false;
      closeDetail(element);
      opened = null;
      stopViewer();
    }

    // Loads the open document in the viewer again, with the panes of the current choice.
    function startViewer() {
      stopViewer();
      for (const choice of showButtons) {
        choice.setAttribute("aria-pressed", String(choice.dataset.show === show));
      }
      viewerReady = new Promise((resolve) => {
        stopViewer = showInViewer(frame, opened, show, (error) => {
          message.textContent = error.message;
          resolve(0);
        }, resolve);
      });
    }

    for (const choice of showButtons) {
      choice.addEventListener("click", () => {
        if (opened && show !== choice.dataset.show) {
          show = choice.dataset.show;
          startViewer();
        }
      });
    }

    // A list as a table, with a header row: each row is a list of cells, each a text or nodes.
    function foldTable(headings, rows, className) {
      const cell = (tag, content) => create(tag, "", ...(Array.isArray(content) ? content : [content ?? ""]));
      return create("table", `fold-table ${className}`,
        create("thead", "", create("tr", "", ...headings.map((heading) => cell("th", heading)))),
        create("tbody", "", ...rows));
    }

    // A cell with a text in at most two lines; the whole of it on hover.
    function clamped(text, className = "") {
      const cell = create("td", `fold-caption ${className}`, create("div", "", text ?? ""));
      cell.title = text ?? "";
      return cell;
    }

    // A row of the tables of a document: its number, page, size, caption and columns, and Save as table.
    // Save as table, which asks for a name in its place: the table of the document becomes a table of its own.
    function saveControl(asset, version, table) {
      const actions = create("span", "save-control");
      const save = button("Save as table", "text-button", () => {
        const input = Object.assign(create("input", ""), { type: "text", value: tableName(titleOf(asset, version), table), maxLength: 200 });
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
      return actions;
    }

    // A row of a list that opens a table or a picture on its own; its links and buttons do what they say.
    function openingRow(row, open) {
      row.classList.add("opening-row");
      row.addEventListener("click", (event) => {
        if (!event.target.closest("button, a, input")) {
          open();
        }
      });
      return row;
    }

    function drawTable(asset, version, table) {
      const header = table.header.filter(Boolean).slice(0, 8).join(" · ");
      const number = button(String(table.table), "text-button page-link", () => openPart("table", table.table));
      number.title = "Show the table";
      return openingRow(create("tr", "",
        create("td", "fold-number", number), create("td", "fold-number", pageLink(table.page, { kind: "table", number: table.table })),
        create("td", "fold-size", `${table.rows.toLocaleString("en")} × ${table.columns.toLocaleString("en")}`),
        clamped(table.caption), clamped(table.description), clamped(header, "model-detail"),
        create("td", "fold-action", saveControl(asset, version, table))), () => openPart("table", table.table));
    }

    // Details: a table of what the list doesn't show, to read.
    // A title that the user or a model gave wins over the one that the converter read from the file.
    const titleOf = (asset, version) => (asset.title_set ? asset.title : version.title ?? asset.title);

    const METADATA_NAMES = Object.fromEntries(METADATA_FIELDS.map(([field, name]) => [field, name]));

    // The authors as a line, "Anna Müller¹ ², Bob Jones²", each with a link to their ORCID, then the affiliations
    // numbered below.
    function drawAuthors(authors) {
      const { affiliations, numbers } = affiliationsOf(authors);
      const line = create("p", "author-line");
      authors.forEach((author, index) => {
        const marks = [...numbers[index], ...(author.equal_contribution ? ["*"] : []), ...(author.corresponding ? ["✉"] : [])];
        line.append(...(index ? [", "] : []), create("span", "author-name", authorName(author)),
          ...(marks.length ? [create("sup", "", marks.join(" "))] : []));
        if (author.orcid) {
          line.append(" ", Object.assign(create("a", "source-link orcid", "ORCID"), {
            href: `https://orcid.org/${author.orcid}`, target: "_blank", rel: "noopener noreferrer", title: author.orcid,
          }));
        }
      });
      const notes = [authors.some((author) => author.equal_contribution) ? "* equal contribution" : null,
        authors.some((author) => author.corresponding) ? "✉ corresponding author" : null].filter(Boolean);
      return [line,
        ...(affiliations.length ? [create("ol", "affiliation-list", ...affiliations.map((text) => create("li", "", text)))] : []),
        ...(notes.length ? [create("p", "model-detail", notes.join(" · "))] : [])];
    }

    // The metadata of the open document: the BibTeX fields and the references, as names and values. The title is
    // in the bar.
    function drawReference(asset) {
      const box = panel("metadata");
      const metadata = asset.metadata ?? {};
      const table = create("dl", "detail-table");
      for (const [field, name, kind] of METADATA_FIELDS) {
        const value = metadata[field];
        if (field === "title" || value === undefined || value === null) {
          continue;
        }
        let shown;
        if (kind === "authors") {
          shown = drawAuthors(value);
        } else if (field === "references") {
          const list = create("ol", "reference-list", ...value.map((item) => create("li", "", item)));
          shown = [create("details", "", create("summary", "", count(value.length, "reference")), list)];
        } else if (field === "doi" || field === "url") {
          shown = [Object.assign(create("a", "source-link", value), {
            href: field === "doi" ? `https://doi.org/${value.replace(/^https?:\/\/(dx\.)?doi\.org\//, "")}` : value,
            target: "_blank", rel: "noopener noreferrer",
          })];
        } else {
          shown = [Array.isArray(value) ? value.join(", ") : String(value)];
        }
        table.append(create("dt", "", name), create("dd", kind === "long" ? "long-value" : "", ...shown));
      }
      box.replaceChildren(table.children.length ? table : create("p", "model-detail",
        "No authors, year or other metadata yet: click Edit, or ask the model to read the first page and fill them in."));
    }

    // The viewer goes to a table or picture of the open document and selects it, as a click on it does, or else to a
    // page: its reveal message (API version 2), which waits for the document. Showing only the text, it shows the
    // pages too first.
    async function goToPage(page, part = null) {
      if (!opened?.pages) {
        return;
      }
      if (show === "text") {
        show = "both";
        startViewer();
      }
      const reference = opened.reference;
      const api = await viewerReady;
      if (opened?.reference !== reference || api < 2) {
        return;
      }
      frame.contentWindow?.postMessage({ type: "doclang-viewer:reveal", ...part, page }, VIEWER);
      frame.focus();
    }

    // A page number that goes to that page in the viewer, and selects the table or picture there.
    const pageLink = (page, part) => (page ? button(String(page), "text-button page-link", () => goToPage(page, part)) : "");

    // A picture or a table of the open document on its own, in place of the document: made from it when shown,
    // never saved. ← goes back to the document; the chat can ask about it (shown below).
    const part = element.querySelector("#document-part");
    // The part on its own, for the chat: only once it is drawn, and only while it belongs to the open document.
    const partState = createPartState();
    part.querySelector("#close-part").addEventListener("click", () => closePart());

    function closePart() {
      partState.close();
      part.hidden = true;
      part.querySelector(".part-body").replaceChildren();
      if (opened) {
        details.hidden = false;
        openDetail(element, backToList);
      }
    }

    async function openPart(kind, number) {
      if (!opened) {
        return;
      }
      const reference = opened.reference;
      const current = partState.begin(reference);
      const title = titleOf(openAsset, openVersion);
      details.hidden = true;
      part.hidden = false;
      openDetail(element, closePart);
      const heading = part.querySelector("h3");
      heading.textContent = `${kind === "picture" ? "Picture" : "Table"} ${number}`;
      const origin = part.querySelector(".detail-origin");
      origin.textContent = `of ${title}`;
      const body = part.querySelector(".part-body");
      const actions = part.querySelector(".part-actions");
      body.replaceChildren(create("p", "model-detail", "Loading…"));
      actions.replaceChildren();
      part.querySelector("#close-part").focus();
      try {
        const shown = kind === "picture" ? await call("picture", reference, number) : await call("tableRows", reference, number);
        if (!partState.isLatest(current)) {
          return;
        }
        const page = shown.page;
        origin.textContent = [`of ${title}`, page ? `page ${page}` : null].filter(Boolean).join(" · ");
        actions.replaceChildren(...(page && opened.pages ? [button("Show in the document", "text-button", () => {
          // Back in the document with the room for the viewer: the list it came from folds.
          closePart();
          fold(null);
          goToPage(page, { kind, number });
        })] : []));
        if (kind === "picture") {
          const about = (facts.pictures ?? []).find((item) => item.picture === number) ?? {};
          const image = Object.assign(create("img", ""), { src: shown.image, alt: shown.description || shown.caption || `Picture ${number}` });
          body.replaceChildren(
            create("figure", "part-picture", image, ...(shown.caption ? [create("figcaption", "", shown.caption)] : [])),
            ...descriptionOf(shown.description),
            ...dataOf(shown.data, reference, number),
            ...((about.labels ?? []).length ? [create("p", "", "Classified as ",
              ...about.labels.map((label) => create("span", "picture-label", label.replaceAll("_", " "))))] : []),
          );
          // Shown only once the image decoded: a broken one is not on screen.
          await image.decode().catch(() => {
            throw new Error(`Picture ${number} could not be shown.`);
          });
        } else {
          const about = { table: number, caption: shown.caption, rows: shown.total_rows };
          actions.prepend(saveControl(openAsset, openVersion, about));
          const [header = [], ...rows] = shown.rows;
          const more = shown.total_rows - rows.length;
          body.replaceChildren(
            ...(shown.caption ? [create("p", "part-caption", shown.caption)] : []),
            ...descriptionOf(shown.description),
            rowsTable(header, rows),
            ...(more > 0 ? [create("p", "model-detail", `${count(more, "more row")}: Save as table to see them all.`)] : []),
          );
        }
        partState.drawn(current, { [kind]: number }, opened?.reference);
      } catch (error) {
        if (partState.isLatest(current)) {
          body.replaceChildren(create("p", "model-detail", error.message));
        }
      }
    }

    // What the file says about a picture or a table. It is no text of the document: often a model wrote it.
    function descriptionOf(text) {
      return text ? [create("p", "part-description", create("span", "model-detail", "Description: "), text)] : [];
    }

    function rowsTable(header, rows) {
      return create("div", "part-table",
        create("table", "fold-table data-rows",
          create("thead", "", create("tr", "", ...header.map((cell) => create("th", "", cell)))),
          create("tbody", "", ...rows.map((row) => create("tr", "", ...row.map((cell) => create("td", "", cell)))))));
    }

    // What an agent measured in a picture: the numbers of a chart, or the places on a map.
    function dataOf(data, reference, number) {
      if (!data) {
        return [];
      }
      const [header, ...rows] = data;
      const places = ["latitude", "longitude"].every((name) => header.includes(name));
      return [
        create("p", "part-data", create("span", "model-detail", `Data: ${count(rows.length, "row")}, measured in the image by an agent. `),
          ...(places ? [button("Show on the globe", "text-button", () => onShowPlaces(reference, number))] : [])),
        rowsTable(header, rows),
      ];
    }

    // The contents of the open document: every heading below the one that it is under. A click goes to its page, or, in
    // a document without pages, shows the text below it.
    function drawContents(contents, pages) {
      panel("contents").replaceChildren(contentsList(contents, (each) => {
        const open = button(each.text || "–", "text-button contents-link", () => (pages ? goToPage(each.page) : openSection(each)));
        open.title = pages ? `Go to page ${each.page}` : "Show the text";
        return pages ? [open, create("span", "model-detail contents-page", String(each.page))] : [open];
      }));
    }

    // The text below a heading, in place of the document. The chat is not told of it: it can read it by itself.
    async function openSection({ heading }) {
      const reference = opened.reference;
      const current = partState.begin(reference);
      details.hidden = true;
      part.hidden = false;
      openDetail(element, closePart);
      const body = part.querySelector(".part-body");
      part.querySelector("h3").textContent = "";
      part.querySelector(".detail-origin").textContent = `of ${titleOf(openAsset, openVersion)}`;
      part.querySelector(".part-actions").replaceChildren();
      body.replaceChildren(create("p", "model-detail", "Loading…"));
      part.querySelector("#close-part").focus();
      try {
        const section = await call("documentSection", reference, heading);
        if (partState.isLatest(current)) {
          part.querySelector("h3").textContent = section.title;
          body.replaceChildren(create("div", "part-section", section.text), ...(section.characters > section.text.length
            ? [create("p", "model-detail", "The rest is too long to show here.")] : []));
        }
      } catch (error) {
        if (partState.isLatest(current)) {
          body.replaceChildren(create("p", "model-detail", error.message));
        }
      }
    }

    // The pictures of the open document, drawn the first time they are shown: each with its number, page and caption.
    function drawPictures() {
      const box = panel("pictures");
      if (box.dataset.drawn === opened?.reference) {
        return;
      }
      box.dataset.drawn = opened?.reference ?? "";
      const reference = opened?.reference;
      const rows = (facts.pictures ?? []).map((item) => {
        const { picture, page, caption, description, labels = [] } = item;
        const image = create("img", "");
        image.alt = description ?? caption ?? `Picture ${picture}`;
        image.loading = "lazy";
        // The thumbnail, and the row, show the picture on its own.
        const open = Object.assign(create("button", "picture-open", image), { type: "button", title: "Show the picture" });
        open.addEventListener("click", () => openPart("picture", picture));
        const thumbnail = create("td", "fold-thumbnail", open);
        call("picture", reference, picture).then(({ image: data }) => {
          image.src = data;
        }).catch(() => image.replaceWith(create("span", "model-detail", "No image")));
        const text = clamped(caption);
        return openingRow(create("tr", "", create("td", "fold-number", String(picture)), create("td", "fold-number", pageLink(page, { kind: "picture", number: picture })),
          thumbnail, text, clamped(description), create("td", "", ...labels.map((label) => create("span", "picture-label", label.replaceAll("_", " "))))),
          () => openPart("picture", picture));
      });
      box.replaceChildren(foldTable(["Picture", "Page", "", "Caption", "Description", "Classified as"], rows, "picture-rows"));
    }

    // The materials that an agent found in this version: what each is, its values and composition with their pages, and
    // how things are made. Without any, there is no fold.
    async function drawMaterials(reference) {
      const materialFold = folds.find((each) => each.dataset.fold === "materials");
      materialFold.hidden = true;
      panel("materials").replaceChildren();
      const { materials, formulations } = await call("materials", reference);
      if (opened?.reference !== reference || !(materials.length + formulations.length)) {
        return;
      }
      const small = (text) => create("div", "model-detail", text);
      const line = (text, place) => {
        const found = create("div", "", text, ...(place.page ? [" ", create("span", "model-detail", "p. ", pageLink(place.page))] : []));
        found.title = place.text ?? "";
        return found;
      };
      const given = ({ property, value, conditions }) => `${property}: ${value}${conditions ? ` (${conditions})` : ""}`;
      const part = ({ material, amount, role }) => [`${material}: ${amount}`, role ? ` (${role})` : ""].join("");
      const CALLED = { formula: "Formula", smiles: "SMILES", inchikey: "InChIKey", pubchem_cid: "PubChem", cas: "CAS", crystal_id: "Crystal", grade: "Grade", synonym: "Also" };
      const rows = materials.map((each) => create("tr", "material-row",
        create("td", "material-name", create("strong", "", each.name), small([each.kind, each.class].filter(Boolean).join(", ")),
          ...Object.entries(each.identifiers ?? {}).map(([kind, values]) => small(`${CALLED[kind] ?? kind}: ${values.join(", ")}`))),
        create("td", "", ...each.values.map((value) => line(given(value), value))),
        create("td", "", ...each.components.map((component) => line(part(component), component))),
        create("td", "material-places", ...each.pictures.map((number) => button(`Picture ${number}`, "text-button page-link", () => openPart("picture", number))),
          small(each.mentions ? count(each.mentions, "mention") : "Only drawn"),
          ...(each.pages.length ? [create("div", "model-detail", "p. ", ...each.pages.slice(0, 12).flatMap((page) => [pageLink(page), " "]))] : []))));
      const made = formulations.map((each) => create("section", "formulation",
        create("h4", "", each.name, ...(each.produces.length ? [create("span", "model-detail", ` → ${each.produces.join(", ")}`)] : [])),
        ...each.ingredients.map((ingredient) => line(part(ingredient), ingredient)),
        ...each.steps.map((step) => line(`${step.step}${step.conditions ? ` (${step.conditions})` : ""}`, step))));
      panel("materials").replaceChildren(
        create("p", "model-detail", "Found in the text and the pictures by an agent. Hover over a value to see the words that it comes from."),
        ...(rows.length ? [foldTable(["Material", "Values", "Made of", "Where"], rows, "material-rows")] : []), ...made);
      materialFold.textContent = count(materials.length, "material");
      materialFold.hidden = false;
    }

    // Details, folded: where it came from, how it was made, its versions, sessions and collections, and the BibTeX.
    function aboutDocument(asset, version, facts = {}) {
      const made = madeWith(version.conversion);
      const source = asset.origin?.type === "analysis" ? "Written by a job, from other documents" : version.url ?? asset.origin?.url ?? (version.path ?? asset.origin?.path ?? "").split("/").at(-1);
      const versionLine = (each) => [`Version ${each.number}`, dateTime(each.created),
        each.pages ? count(each.pages, "page") : null, formatSize(each.bytes), editedLine(each)].filter(Boolean).join(" · ");
      return [
        ["ID", idValue(asset.id)],
        ["Title in the file", asset.title_set && version.title !== asset.title ? version.title : null],
        ["Source", source],
        ["Format", (version.format ?? "").toUpperCase()],
        ["Pages", version.pages ? version.pages.toLocaleString("en") : null],
        ["Tables", version.tables ? version.tables.toLocaleString("en") : null],
        ["Pictures", facts.pictures?.length ? facts.pictures.length.toLocaleString("en") : null],
        ["Size", formatSize(version.bytes)],
        ["Read", dateTime(version.created)],
        ["Made from", editedLine(version)],
        ["Converted with", made.text],
        ["Model weights", made.title],
        ["Versions", [...asset.versions].reverse().map(versionLine)],
        ["Used in", asset.sessions.map((session) => session.summary ?? session.started)],
        ["Collections", asset.collections.map((collection) => collection.name).join(", ")],
        ["BibTeX", create("pre", "bibtex", bibtex(titleOf(asset, version), asset.metadata))],
      ];
    }

    // The version of the open document: a menu of all of them, the newest first, when there is more than one.
    function versionChoice(asset, version) {
      if (asset.versions.length < 2) {
        return `version ${version.number}`;
      }
      const choice = create("select", "version-choice", ...[...asset.versions].reverse().map((each) =>
        Object.assign(create("option", "", versionLabel(asset, each)), { value: String(each.number) })));
      choice.value = String(version.number);
      choice.setAttribute("aria-label", "Version of the document");
      choice.addEventListener("change", () => switchVersion(asset.versions.find((each) => String(each.number) === choice.value)));
      return choice;
    }

    // Another version in place of the open one, with the same fold open and the same panes. When it can't be read, the
    // open one stays.
    async function switchVersion(version) {
      const before = { reference: opened.reference, show, open: folds.find((each) => each.getAttribute("aria-expanded") === "true")?.dataset.fold };
      const form = panel("metadata").querySelector(".metadata-form");
      await openDocument(openAsset, version);
      if (opened?.reference === version.reference) {
        if (form) {
          // The metadata is that of all versions: what was typed stays.
          panel("metadata").replaceChildren(form);
        }
        if (opened.pages && show !== before.show) {
          show = before.show;
          startViewer();
        }
        if (before.open && !folds.find((each) => each.dataset.fold === before.open).hidden) {
          fold(before.open, true);
        }
        details.querySelector(".version-choice")?.focus();
      } else if (opened?.reference === before.reference && openVersion) {
        drawAbout(openAsset, openVersion, facts);
        state.show({ mode: "document", document: before.reference });
      }
    }

    // The bar, the metadata and Details of the open document. The name of its file is in Details.
    function drawAbout(asset, version, facts) {
      const title = titleOf(asset, version);
      const heading = details.querySelector("h3");
      heading.textContent = title;
      heading.title = title;
      details.querySelector(".detail-origin").replaceChildren(versionChoice(asset, version), ` · ${[`read ${dateTime(version.created)}`,
        formatSize(version.bytes), facts.pages ? count(facts.pages, "page") : null].filter(Boolean).join(" · ")}`);
      if (!panel("metadata").querySelector(".metadata-form")) {
        drawReference(asset);
      }
      panel("details").replaceChildren(detailsBox({ rows: aboutDocument(asset, version, facts) }).querySelector("dl"));
      openAsset = asset;
      openVersion = version;
    }

    async function openDocument(asset, version) {
      message.textContent = "Opening the document…";
      const current = state.begin({ mode: "document" });
      try {
        const { name, data, pages, tables, pictures, contents } = await call("viewDocument", version.reference);
        if (!state.isLatest(current)) {
          return;
        }
        message.textContent = "";
        // The open version's own title: an older version can differ from the document now.
        closePart();
        facts = { pages, tables: tables.length, pictures };
        fold(null);
        panel("metadata").replaceChildren();
        drawAbout(asset, version, facts);
        const contentsFold = folds.find((each) => each.dataset.fold === "contents");
        contentsFold.hidden = !contents.length;
        contentsFold.textContent = count(contents.length, "heading");
        drawContents(contents, pages);
        const tableFold = folds.find((each) => each.dataset.fold === "tables");
        tableFold.hidden = !tables.length;
        tableFold.textContent = count(tables.length, "table");
        details.querySelector(".document-table-list").replaceChildren(foldTable(
          ["Table", "Page", "Rows × columns", "Caption", "Description", "Columns", ""], tables.map((table) => drawTable(asset, version, table)),
          "table-rows"));
        const pictureFold = folds.find((each) => each.dataset.fold === "pictures");
        pictureFold.hidden = !pictures.length;
        pictureFold.textContent = count(pictures.length, "picture");
        delete panel("pictures").dataset.drawn;
        // A PDF opens on its pages and its text side by side, another document on its pages. One without page
        // images has only its text, so there is no choice.
        opened = { name, data, pages, reference: version.reference };
        show = pages && (version.format ?? "").toLowerCase() === "pdf" ? "both" : "pages";
        showGroup.hidden = !pages;
        startViewer();
        // They come a moment later: reading them should not keep the document waiting.
        drawMaterials(version.reference).catch((error) => {
          if (opened?.reference === version.reference) {
            message.textContent = error.message;
          }
        });
        list.hidden = true;
        details.hidden = false;
        openDetail(element, backToList);
        back.focus();
        // The document version is open. Which page the viewer shows, or what is selected in it, is not known here.
        state.drawn(current, { document: version.reference });
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
          state.failed(current);
        }
      }
    }

    // ← and the other ways back (detail-view.js): the list, loaded again if it may be older than the document.
    function backToList() {
      closeDocument();
      if (stale) {
        listDocuments();
      } else {
        state.show(listShown);
        cards.querySelector("button")?.focus();
      }
    }
    back.addEventListener("click", backToList);

    // The title and metadata of the open document, as a form below the bar. Never its content.
    // The authors in the form: one row each, with names, ORCID, affiliations (with semicolons) and two marks; ↑ moves
    // one up, × takes it away. value() gives them as the backend has them.
    function authorsEditor(authors) {
      const rows = create("div", "author-rows");
      const field = (author, key, label, width) => Object.assign(create("input", width), {
        type: "text", value: key === "affiliations" ? (author.affiliations ?? []).join("; ") : author[key] ?? "",
        placeholder: label, maxLength: key === "affiliations" ? 3000 : 100, ariaLabel: label, name: `author-${key}`,
      });
      const mark = (author, key, label) => {
        const box = Object.assign(create("input", ""), { type: "checkbox", checked: Boolean(author[key]), name: `author-${key}` });
        return create("label", "author-mark", box, label);
      };
      function addRow(author = {}) {
        const row = create("div", "author-row",
          field(author, "first_name", "First name", ""), field(author, "last_name", "Last name", ""),
          field(author, "orcid", "ORCID", ""), field(author, "affiliations", "Affiliations, with semicolons", "wide-input"),
          mark(author, "equal_contribution", "Equal"), mark(author, "corresponding", "Corresponding"),
          button("↑", "text-button", () => row.previousElementSibling?.before(row)),
          button("×", "text-button", () => row.remove()));
        rows.append(row);
        return row;
      }
      authors.forEach((author) => addRow(author));
      const add = button("Add an author", "text-button", () => addRow().querySelector("input").focus());
      const value = () => [...rows.children].map((row) => {
        const read = (key) => row.querySelector(`[name="author-${key}"]`);
        return {
          first_name: read("first_name").value, last_name: read("last_name").value, orcid: read("orcid").value,
          affiliations: read("affiliations").value.split(";"),
          equal_contribution: read("equal_contribution").checked, corresponding: read("corresponding").checked,
        };
      });
      return { element: create("div", "authors-editor", rows, add), value };
    }

    function metadataForm(asset, version) {
      const current = { ...asset.metadata, ...(asset.title_set ? { title: asset.title } : {}) };
      const form = create("form", "server-form metadata-form");
      form.autocomplete = "off";
      const inputs = {};
      const labels = METADATA_FIELDS.map(([field, name, kind]) => {
        const value = current[field];
        if (kind === "authors") {
          const editor = authorsEditor(value ?? []);
          inputs[field] = editor;
          return create("div", "wide author-field", create("span", "", name), editor.element);
        }
        const input = create(kind === "long" || kind === "lines" ? "textarea" : kind === "choice" ? "select" : "input", "");
        if (kind === "choice") {
          input.append(create("option", "", ""), ...ENTRY_TYPES.map((type) => create("option", "", type)));
        }
        Object.assign(input, { name: field, value: Array.isArray(value) ? value.join(kind === "lines" ? "\n" : "; ") : value ?? "" });
        // As long as document_metadata.py takes them.
        const longest = { summary: 2000, note: 500, url: 1000, references: 1000000 }[field] ?? (kind === "list" ? 5000 : 300);
        if (kind === "lines") {
          input.rows = 6;
          input.maxLength = longest;
          input.placeholder = "One on each line";
        } else if (kind === "long") {
          input.rows = field === "summary" ? 3 : 2;
          input.maxLength = longest;
        } else if (kind !== "choice") {
          input.type = "text";
          input.maxLength = longest;
        }
        if (kind === "year") {
          input.inputMode = "numeric";
          input.placeholder = "2006";
        }
        if (kind === "list") {
          input.placeholder = "With semicolons";
        }
        if (field === "title") {
          input.placeholder = version.title ? `Empty: “${version.title}”, from the file` : "Empty: the title in the file";
        }
        inputs[field] = input;
        return create("label", ["long", "lines"].includes(kind) || field === "title" ? "wide" : "", `${name} `, input);
      });
      const save = Object.assign(create("button", "", "Save"), { type: "submit" });
      const status = create("p", "model-detail", "Only the title and the metadata change, never the content. "
        + "Every change is kept.");
      const close = () => drawReference(openAsset);
      form.append(
        create("div", "metadata-fields", ...labels),
        status,
        create("div", "form-actions", button("Cancel", "secondary", close), save),
      );
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const written = Object.fromEntries(Object.entries(inputs).map(([field, input]) =>
          [field, typeof input.value === "function" ? input.value() : input.value]));
        const { set, remove } = metadataChanges(current, written);
        if (!Object.keys(set).length && !remove.length) {
          close();
          return;
        }
        save.disabled = true;
        try {
          const changed = await call("editMetadata", asset.id, set, remove);
          stale = true;
          form.remove();
          const shown = changed.asset.versions.find((each) => each.number === openVersion.number) ?? changed.version;
          drawAbout(changed.asset, shown, facts);
          message.textContent = "Saved.";
        } catch (error) {
          status.textContent = error.message;
        } finally {
          save.disabled = false;
        }
      });
      return form;
    }

    function editMetadata() {
      if (!openAsset) {
        return;
      }
      // The form takes the place of the metadata, in its fold.
      const form = metadataForm(openAsset, openVersion);
      panel("metadata").replaceChildren(form);
      fold("metadata", true);
      form.querySelector("input").focus();
    }
    editButton.addEventListener("click", editMetadata);

    // A new title, below a row of the list.
    function renameForm(asset, row) {
      const form = create("form", "rename-form");
      form.autocomplete = "off";
      const current = asset.versions.at(-1);
      const input = Object.assign(create("input", ""), { type: "text", maxLength: 300, value: asset.title_set ? asset.title : "" });
      input.placeholder = current.title ? `Empty: “${current.title}”, from the file` : "Empty: the title in the file";
      input.setAttribute("aria-label", "Title");
      const save = Object.assign(create("button", "", "Rename"), { type: "submit" });
      form.append(input, save);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const { set, remove } = metadataChanges(asset.title_set ? { title: asset.title } : {}, { title: input.value });
        if (!Object.keys(set).length && !remove.length) {
          row.extra.hidden = true;
          return;
        }
        save.disabled = true;
        try {
          await call("editMetadata", asset.id, set, remove);
          await listDocuments();
        } catch (error) {
          save.disabled = false;
          message.textContent = error.message;
        }
      });
      return form;
    }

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
      const made = madeWith(version.conversion);
      const how = create("span", "model-detail", editedLine(version) ?? made.text);
      how.title = made.title;
      row.append(
        create("span", "", `Version ${version.number}`),
        create("span", "model-detail", [dateTime(version.created), version.pages ? count(version.pages, "page") : null,
          count(version.tables ?? 0, "table"), formatSize(version.bytes)].filter(Boolean).join(" · ")),
        how,
        actions,
      );
      return row;
    }

    // One row: the first page, the title, one line with the file, pages, tables and size, the collections, and a menu.
    // Below the row, what the menu shows: the versions, the sessions, a collection to add it to, or the trash.
    function drawDocument(asset) {
      const current = asset.versions.at(-1);
      return listRow({
        picture: drawPicture(current, formatLabel(asset)),
        title: asset.title,
        line: [rowId(asset.id), " · ", documentLine(asset), ...(current.number > 1 ? [" · ", create("span", "document-version", `v${current.number}`)] : [])],
        chips: asset.collections.map((collection) => button(collection.name, "collection-chip", () => onOpenCollection(collection))),
        onOpen: () => openDocument(asset, current),
        menu: (row, anchor) => openMenu(asset, row, anchor),
      });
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
          // Only the versions that it showed: a version saved since then stays.
          await call("deleteDocuments", { ids: [asset.id], expected: { [asset.id]: asset.versions.map(({ number }) => number) } });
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

    // The menu of a row (detail-view.js).
    const rowMenu = createRowMenu(element);
    const closeMenu = rowMenu.close;

    function openMenu(asset, row, anchor) {
      const current = asset.versions.at(-1);
      const item = (text, action, className = "") => ({ text, action, danger: className === "danger" });
      const items = [item("Open", () => openDocument(asset, current)),
        item("Rename…", () => {
          showExtra(row, renameForm(asset, row));
          row.extra.querySelector("input").focus();
        }),
        item("Edit details…", () => openDocument(asset, current).then(editMetadata))];
      if (/^https?:\/\//.test(asset.origin?.url ?? "")) {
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
      items.push("-", item("Move to the trash…", () => confirmTrash(asset, row), "danger"));
      rowMenu.open(anchor, items);
    }

    // Opens the document that a reference such as 3f0c1a2b_v1 means, in its newest version, or with exact in that one.
    // It doesn't need the list.
    async function open(reference, exact = false) {
      const current = state.begin({ mode: "document" });
      message.textContent = "Opening the document…";
      try {
        const found = await call("documentByReference", reference);
        if (state.isLatest(current)) {
          stale = true;
          await openDocument(found.asset, versionToOpen(found, exact));
        }
      } catch (error) {
        if (state.isLatest(current)) {
          closeDocument();
          message.textContent = error.message;
          state.failed(current);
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

    // The whole library, or only the members of a collection; filters: { model, pipeline } of /library list.
    function load(collection = null, filters = {}) {
      filtered = collection;
      made = { model: filters.model, pipeline: filters.pipeline };
      return listDocuments();
    }

    // The list again, with the same filter, after a change such as a job that added documents. An open document
    // stays open: its list is loaded again when you go back to it.
    function refresh() {
      if (!details.hidden) {
        stale = true;
        return redrawOpen();
      }
      return listDocuments();
    }

    // The title, metadata and Details of the open document again, as the catalogue has them now, such as after a
    // model changed them. The viewer stays as it is: the content never changes here.
    async function redrawOpen() {
      if (!openAsset || !openVersion || details.hidden) {
        return;
      }
      const reference = opened?.reference;
      const { asset } = await call("documentByReference", reference);
      if (opened?.reference !== reference) {
        return;
      }
      const version = asset.versions.find((each) => each.number === openVersion.number) ?? openVersion;
      drawAbout(asset, version, facts);
    }

    // What the chat is told is on screen (screen-context.js): the open document, and a picture or a table of it
    // shown on its own.
    return {
      load, open, openPart, refresh,
      screen: () => libraryScreen({ ...state.now, reading: show, pages: opened?.pages, part: opened ? partState.part : null }),
    };
  }

  // What the Library shows, for the chat (screen-context.js), from the panel's own state: the list with the filters
  // that were applied, or the open document version, how it is read, and a picture or table of it on its own
  // ({ picture: 3 }) once that is drawn. While loading or after an error, only the mode and status.
  function libraryScreen({ mode, status, filters = {}, document, reading, pages, part }) {
    if (status !== "ready") {
      return { mode, status };
    }
    if (mode === "list") {
      const applied = Object.entries(filters).filter(([, value]) => typeof value === "string" && value.trim());
      return { mode, status, ...Object.fromEntries(applied) };
    }
    if (!document) {
      return null;
    }
    const [kind, number] = Object.entries(part ?? {})[0] ?? [];
    // A document without page images shows only its text, whatever the choice says (Codex's review, R5).
    const effective = pages === 0 || pages === null ? "text" : reading;
    return {
      mode: "document", status: "ready", document,
      ...(["pages", "text", "both"].includes(effective) ? { reading: effective } : {}),
      ...(kind ? { part: { kind, number, display: "standalone" } } : {}),
    };
  }

  // The picture or table of the open document shown on its own. A request names its document; only the latest one
  // that is drawn while that document is still open counts. Closing, or a new request, clears it.
  function createPartState() {
    let latest = 0;
    let shown = null;
    return {
      begin(document) {
        latest += 1;
        shown = null;
        return { ticket: latest, document };
      },
      isLatest: (request) => request.ticket === latest,
      drawn(request, part, openDocument) {
        if (request.ticket === latest && request.document === openDocument) {
          shown = part;
        }
      },
      close() {
        latest += 1;
        shown = null;
      },
      get part() { return shown; },
    };
  }

  // Headings as nested lists, each below the one that it is under. draw: what stands for a heading.
  function contentsList(contents, draw) {
    const top = create("ol", "contents-list");
    const lists = new Map();
    const items = new Map();
    for (const each of contents) {
      const item = create("li", "", create("div", "contents-line", ...draw(each)));
      items.set(each.heading, item);
      let list = top;
      if (each.parent) {
        list = lists.get(each.parent) ?? create("ol", "");
        if (!lists.has(each.parent)) {
          lists.set(each.parent, list);
          items.get(each.parent).append(list);
        }
      }
      list.append(item);
    }
    return top;
  }

  // The line above a list that /library --model or --pipeline filters, or "" for none.
  function madeLine({ model, pipeline } = {}) {
    const parts = [model && `the model ${model}`, pipeline && `the ${pipeline} pipeline`].filter(Boolean);
    return parts.length ? `Only the documents whose current version was made with ${parts.join(" and ")}` : "";
  }

  return { createLibraryPanel, libraryScreen, createPartState, contentsList, tableName, viewerAddress, documentLine, formatLabel, madeWith, editedLine, versionToOpen, versionLabel, madeLine, metadataChanges, METADATA_FIELDS, bibtex, authorName, affiliationsOf };
})();

if (typeof module !== "undefined") {
  module.exports = { libraryScreen, createPartState, contentsList, tableName, viewerAddress, documentLine, formatLabel, madeWith, editedLine, versionToOpen, versionLabel, madeLine, metadataChanges, METADATA_FIELDS, bibtex, authorName, affiliationsOf };
}
