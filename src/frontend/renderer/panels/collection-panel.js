// The Collections view: named groups of documents and tables, each with a description and topics. Also the
// collection chips and "Add to collection…" of the cards in the Library and Assets views.
const { createCollectionPanel, collectionChips, collectionLine, topicList, createCollectionState, collectionScreen } = (() => {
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

  const count = (number, name) => `${number.toLocaleString("en")} ${name}${number === 1 ? "" : "s"}`;

  // "3 documents · 1 table · 1 in the trash".
  function collectionLine({ documents, tables, in_trash: inTrash }) {
    return [count(documents, "document"), count(tables, "table"), ...(inTrash ? [`${inTrash} in the trash`] : [])].join(" · ");
  }

  // "basins, Xinjiang" → ["basins", "Xinjiang"].
  const topicList = (text) => text.split(",").map((topic) => topic.trim()).filter(Boolean);

  function topicChips(topics) {
    return create("span", "topic-chips", ...topics.map((topic) => create("span", "topic-chip", topic)));
  }

  // The collections of a card, and a button to add it to one more. onOpen(collection) shows a collection.
  // A name as the backend compares names: case and repeated spaces not counted.
  const nameKey = (name) => String(name).split(/\s+/).filter(Boolean).join(" ").toLowerCase();

  function collectionChips(asset, { call, onOpen, onChanged, onError }) {
    const line = create("p", "model-detail collection-chips");
    const chips = asset.collections.map((collection) =>
      button(collection.name, "collection-chip", () => onOpen(collection)));
    const add = button("Add to collection…", "text-button", async () => {
      const input = create("input", "");
      input.type = "text";
      input.maxLength = 100;
      input.placeholder = "Name of a collection";
      input.setAttribute("aria-label", "Name of a collection");
      const names = create("datalist", "");
      names.id = `collections-for-${asset.id}`;
      input.setAttribute("list", names.id);
      // The suggested collections by name, so that the one chosen is sent by its whole ID: a typed name could also
      // be read as an ID (plan of the chat's screen context, §11 R2).
      const known = new Map();
      const save = button("Add", "", async () => {
        save.disabled = true;
        try {
          const target = known.get(nameKey(input.value)) ?? input.value;
          await call("changeCollection", { action: "add", collection: target, ids: [asset.id] });
          onChanged();
        } catch (error) {
          onError(error);
          save.disabled = false;
        }
      });
      const cancel = button("Cancel", "text-button", () => {
        line.replaceChildren(...head());
        add.focus();
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          save.click();
        } else if (event.key === "Escape") {
          cancel.click();
        }
      });
      line.replaceChildren(...head(), input, names, save, cancel);
      input.focus();
      try {
        const { collections } = await call("collections");
        for (const { id, name } of collections) {
          known.set(nameKey(name), id);
        }
        names.replaceChildren(...collections.map(({ name }) => Object.assign(document.createElement("option"), { value: name })));
      } catch {
        // The names are only a help: a name can still be typed.
      }
    });
    const head = () => [
      ...(chips.length ? ["In: ", ...chips.flatMap((chip, index) => (index ? [" ", chip] : [chip])), " · "] : []), add,
    ];
    line.append(...head());
    // Opens the form at once, such as from the menu of a document.
    line.startAdding = () => add.click();
    return line;
  }

  function createCollectionPanel({ element, call, onOpenDocument, onOpenTable, onShowLibrary, onShowAssets }) {
    const list = element.querySelector(".collection-list");
    const cards = list.querySelector(".card-list");
    const details = element.querySelector(".collection-details");
    const message = element.querySelector(".page-message");
    const newButton = element.querySelector("#new-collection");
    const newForm = element.querySelector("#new-collection-form");
    // What is drawn, for the chat, and which request may draw it: only the latest one.
    const state = createCollectionState();
    const filter = create("p", "model-detail collection-filter");
    filter.hidden = true;
    list.before(filter);
    const pager = createListPager(cards, { onMore: (cursor) => more(cursor), onRefresh: () => load() });
    // The menu of a row, and the first page of each member (detail-view.js).
    const rowMenu = createRowMenu(element);
    const drawPicture = createThumbnails(element, call);
    // Shown and copied, for people. The app itself always sends the whole ID (plan of the chat's screen context, §9.1).
    const shortId = (collection) => collection.id.slice(0, 8);

    // Shows something below a row, with Close; as in the Library.
    function showExtra(row, ...content) {
      const close = button("Close", "text-button", () => {
        row.extra.hidden = true;
        row.extra.replaceChildren();
      });
      row.extra.replaceChildren(...content, create("div", "form-actions", close));
      row.extra.hidden = false;
      return close;
    }

    function confirmTrash(collection, row) {
      const keep = showExtra(row, create("p", "", "Move the collection to the trash? Its documents and tables stay."));
      keep.textContent = "Keep";
      const move = button("Move to the trash", "danger", () => change({ action: "delete", collection: collection.id }, true));
      keep.after(move);
      move.focus();
    }

    function collectionMenu(collection, row, anchor) {
      rowMenu.open(anchor, [
        { text: "Open", action: () => open(collection.id) },
        { text: "Show in the library", action: () => onShowLibrary(collection) },
        { text: "Show in the assets", action: () => onShowAssets(collection) },
        { text: `Copy the ID (${shortId(collection)})`, action: () => navigator.clipboard.writeText(shortId(collection)) },
        "-",
        { text: "Move to the trash…", action: () => confirmTrash(collection, row), danger: true },
      ]);
    }

    // One row, as in the Library: the name, its description or what it holds, and its topics.
    function drawCollection(collection) {
      return listRow({
        picture: labelPicture(String(collection.documents + collection.tables), "collection-count"),
        title: collection.name,
        line: [rowId(collection.id), " · ", [collection.description, collectionLine(collection)].filter(Boolean).join(" · ")],
        chips: collection.topics.map((topic) => button(topic, "collection-chip", () => load(topic))),
        onOpen: () => open(collection.id),
        menu: (row, anchor) => collectionMenu(collection, row, anchor),
      });
    }

    // All collections, or those with a topic.
    let topic = null;
    async function load(wanted = topic) {
      topic = wanted;
      const current = state.begin("list", topic);
      details.hidden = true;
      list.hidden = false;
      closeDetail(element);
      message.textContent = "Loading the collections…";
      try {
        const page = await call("collections", null, topic ?? undefined);
        if (!state.isLatest(current)) {
          return;
        }
        cards.replaceChildren(...page.collections.map(drawCollection));
        pager.update(page, true);
        filter.hidden = !topic;
        filter.replaceChildren(`Only the topic “${topic}” · `, button("Show all", "text-button", () => load(null)));
        message.textContent = page.collections.length ? "" : topic ? `No collection has the topic “${topic}”.`
          : "No collections yet. Make one with New collection, /collections new <name>, or /library add <folder> --collection <name>.";
        state.drawn(current);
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
        const page = await call("collections", cursor, topic ?? undefined);
        if (state.isLatest(current)) {
          cards.append(...page.collections.map(drawCollection));
          pager.update(page, false);
        }
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
        }
      }
    }

    // A change; the view then shows the list (delete), or the collection again.
    async function change(body, toList = false) {
      message.textContent = "Saving…";
      try {
        const changed = await call("changeCollection", body);
        message.textContent = "";
        if (toList) {
          await load();
        } else {
          await open(changed.id);
        }
        return changed;
      } catch (error) {
        message.textContent = error.message;
        return null;
      }
    }

    // One member, as a row of the Library: its first page, title, one line, and a menu with Open and Remove.
    function drawMember(collection, { asset, path }) {
      const table = asset.kind === "structured";
      const latestVersion = asset.versions.at(-1);
      const trash = asset.state === "trash";
      const openIt = trash || !latestVersion ? null
        : () => (table ? onOpenTable : onOpenDocument)(latestVersion.reference);
      const label = table ? "TABLE" : (latestVersion?.format ?? "").slice(0, 4).toUpperCase() || "DOC";
      const remove = { text: "Remove from the collection", danger: true,
        action: () => change({ action: "remove", collection: collection.id, ids: [asset.id] }) };
      return listRow({
        picture: table || trash ? labelPicture(label) : drawPicture(latestVersion, label),
        title: asset.title,
        line: [rowId(asset.id), " · ", [table ? "Table" : null, path, latestVersion?.number > 1 ? `version ${latestVersion.number}` : null,
          trash ? "in the trash" : null].filter(Boolean).join(" · ") || (table ? "Table" : "Document")],
        onOpen: openIt,
        menu: (row, anchor) => rowMenu.open(anchor, [...(openIt ? [{ text: "Open", action: openIt }, "-"] : []), remove]),
      });
    }

    function editForm(collection) {
      const form = create("form", "server-form");
      form.autocomplete = "off";
      const name = Object.assign(create("input", ""), { name: "name", type: "text", maxLength: 100, required: true, value: collection.name });
      const description = Object.assign(create("textarea", ""), { name: "description", maxLength: 2000, rows: 4, value: collection.description });
      const topics = Object.assign(create("input", ""), { name: "topics", type: "text", value: collection.topics.join(", ") });
      topics.placeholder = "basins, Xinjiang";
      const save = Object.assign(create("button", "", "Save"), { type: "submit" });
      form.append(
        create("h3", "", "Description"),
        create("label", "", "Name ", name),
        create("label", "", "Description ", description),
        create("label", "", "Topics, with commas ", topics),
        create("p", "model-detail", "Each change is a new version of the description document, so the old ones stay."),
        create("div", "form-actions", button("Cancel", "secondary", () => {
          form.remove();
          state.editing(false);
        }), save),
      );
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        save.disabled = true;
        change({
          action: "describe", collection: collection.id, name: name.value,
          description: description.value, topics: topicList(topics.value),
        }).finally(() => {
          save.disabled = false;
        });
      });
      return form;
    }

    // Shows one collection and its members, latest added first.
    async function open(wanted, cursor = null) {
      // More members keep the collection that is shown; another collection replaces it.
      const current = cursor ? state.more() : state.begin("detail");
      if (current === null) {
        return;
      }
      message.textContent = cursor ? "" : "Opening the collection…";
      try {
        const page = await call("collectionMembers", wanted, cursor);
        if (!state.isLatest(current)) {
          return;
        }
        message.textContent = "";
        const { collection } = page;
        const rows = page.members.map((member) => drawMember(collection, member));
        if (cursor && state.shown === collection.id) {
          details.querySelector(".member-list").append(...rows);
        } else {
          const members = create("div", "card-list document-rows member-list", ...rows);
          filter.hidden = true;
          const edit = button("Edit", "text-button", () => {
            details.querySelector("form")?.remove();
            details.querySelector(".detail-bar").after(editForm(collection));
            details.querySelector("form input").focus();
            state.editing(true);
          });
          const more = button("⋯", "row-menu-button", () => rowMenu.open(more, [
            { text: "Show in the library", action: () => onShowLibrary(collection) },
            { text: "Show in the assets", action: () => onShowAssets(collection) },
            ...(collection.description_document ? [{ text: `Open its description document (version ${collection.description_version})`,
              action: () => onOpenDocument(collection.description_document) }] : []),
            { text: `Copy the ID (${shortId(collection)})`, action: () => navigator.clipboard.writeText(shortId(collection)) },
          ]));
          more.setAttribute("aria-label", `More for “${collection.name}”`);
          more.setAttribute("aria-haspopup", "menu");
          const bar = detailBar({
            title: collection.name, label: "All collections", back: () => load(),
            origin: collectionLine(collection), tools: [edit, more],
          });
          details.replaceChildren(
            bar,
            create("p", collection.description ? "collection-description" : "model-detail",
              collection.description || "No description yet. Write one with Edit, or ask a chat model to propose one."),
            ...(collection.topics.length ? [create("p", "model-detail", topicChips(collection.topics))] : []),
            // Details: a table to read. The description document opens from the ⋯ menu.
            detailsBox({ rows: [
              ["ID", idValue(collection.id)],
              ["Name", collection.name],
              ["Documents", collection.documents.toLocaleString("en")],
              ["Tables", collection.tables.toLocaleString("en")],
              ["In the trash", collection.in_trash ? collection.in_trash.toLocaleString("en") : null],
              ["Topics", collection.topics.join(", ")],
              ["Description", collection.description_document
                ? `a document of its own, version ${collection.description_version} (${collection.description_document})` : null],
            ] }),
            members,
            ...(page.members.length ? [] : [create("p", "model-detail", "No documents or tables yet. Use Add to a collection… in the menu of a row in the Library or the Assets, or /collections add.")]),
          );
          list.hidden = true;
          details.hidden = false;
          openDetail(element, () => load());
          element.scrollTop = 0;
          bar.back.focus();
        }
        details.querySelector(".members-more")?.remove();
        if (page.has_more) {
          details.append(button("Show more", "text-button members-more", () => open(collection.id, page.next_cursor)));
        }
        state.drawn(current, collection.id);
      } catch (error) {
        if (state.isLatest(current)) {
          message.textContent = error.message;
          state.failed(current);
        }
      }
    }

    newButton.addEventListener("click", () => {
      newForm.hidden = false;
      newForm.elements.name.focus();
    });
    element.querySelector("#cancel-new-collection").addEventListener("click", () => {
      newForm.hidden = true;
      newForm.reset();
    });
    newForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = newForm.querySelector("button[type=submit]");
      submit.disabled = true;
      const made = await change({
        action: "new", name: newForm.elements.name.value, description: newForm.elements.description.value,
        topics: topicList(newForm.elements.topics.value),
      });
      submit.disabled = false;
      if (made) {
        newForm.hidden = true;
        newForm.reset();
      }
    });

    return { load: (wanted = null) => load(wanted), open, screen: () => state.screen };
  }

  // What the Collections view shows, and which request may change it. Only the latest request draws: an older
  // answer that arrives later changes nothing. A new list or collection clears what was shown until it is drawn;
  // more rows of the same list or collection keep it.
  // The shared request rules of every view (screen-context.js), and whether the open collection is being edited.
  function createCollectionState() {
    const views = typeof screenContext !== "undefined" ? screenContext : require("../screen-context.js");
    const view = views.createViewState({ mode: "list", shown: null, topic: null });
    let editing = false;
    return {
      begin(mode, topic = null) {
        editing = false;
        return view.begin({ mode, shown: null, topic: mode === "list" ? topic : null });
      },
      more: () => view.more(),
      isLatest: (ticket) => view.isLatest(ticket),
      drawn(ticket, shown = null) {
        if (view.isLatest(ticket)) {
          // Another page of the same collection keeps the edit form; anything else is not being edited.
          editing = editing && view.now.status === "ready" && view.now.shown === shown;
          view.drawn(ticket, { shown });
        }
      },
      failed: (ticket) => view.failed(ticket),
      editing(on) {
        if (view.now.mode === "detail" && view.now.status === "ready") {
          editing = on;
        }
      },
      get shown() { return view.now.shown; },
      get screen() { return collectionScreen({ ...view.now, editing }); },
    };
  }

  // For the chat (screen-context.js): the list, maybe of one topic, or one collection by its whole ID, being edited
  // or not. While loading or after an error, only the mode and status: nothing in it is confirmed.
  function collectionScreen({ mode, status, shown, topic, editing }) {
    if (status !== "ready") {
      return { mode, status };
    }
    if (mode === "detail") {
      return shown ? { mode: editing ? "edit" : "detail", status, collection_id: shown } : null;
    }
    return { mode: "list", status, ...(topic ? { topic } : {}) };
  }

  return { createCollectionPanel, collectionChips, collectionLine, topicList, createCollectionState, collectionScreen };
})();

if (typeof module !== "undefined") {
  module.exports = { collectionLine, topicList, createCollectionState, collectionScreen };
}
