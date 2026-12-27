// The Collections view: named groups of documents and tables, each with a description and topics. Also the
// collection chips and "Add to collection…" of the cards in the Library and Assets views.
const { createCollectionPanel, collectionChips, collectionLine, topicList } = (() => {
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
      const save = button("Add", "", async () => {
        save.disabled = true;
        try {
          await call("changeCollection", { action: "add", collection: input.value, ids: [asset.id] });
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
    let latest = 0;
    let shown = null;
    const filter = create("p", "model-detail collection-filter");
    filter.hidden = true;
    list.before(filter);
    const pager = createListPager(cards, { onMore: (cursor) => more(cursor), onRefresh: () => load() });

    function drawCollection(collection) {
      const card = create("section", "server");
      const actions = create("span", "server-actions");
      const openButton = button("Open", "text-button", () => open(collection.id.slice(0, 8)));
      const remove = button("Delete", "text-button", () => {
        const keep = button("Keep", "text-button", () => {
          actions.replaceChildren(openButton, remove);
          remove.focus();
        });
        actions.replaceChildren(
          create("span", "model-detail", "Move the collection to the trash? Its documents and tables stay."), keep,
          button("Move to trash", "text-button danger", () => change({ action: "delete", collection: collection.id.slice(0, 8) }, true)),
        );
        keep.focus();
      });
      actions.append(openButton, remove);
      card.append(
        create("header", "server-title", create("h3", "", collection.name), create("code", "model-detail", collection.id.slice(0, 8))),
        ...(collection.description ? [create("p", "collection-description", collection.description)] : []),
        ...(collection.topics.length ? [create("p", "model-detail", topicChips(collection.topics))] : []),
        create("div", "asset-version", create("span", "model-detail", collectionLine(collection)), actions),
      );
      return card;
    }

    // All collections, or those with a topic.
    let topic = null;
    async function load(wanted = topic) {
      const current = ++latest;
      topic = wanted;
      shown = null;
      details.hidden = true;
      list.hidden = false;
      message.textContent = "Loading the collections…";
      try {
        const page = await call("collections", null, topic ?? undefined);
        if (current !== latest) {
          return;
        }
        cards.replaceChildren(...page.collections.map(drawCollection));
        pager.update(page, true);
        filter.hidden = !topic;
        filter.replaceChildren(`Only the topic “${topic}” · `, button("Show all", "text-button", () => load(null)));
        message.textContent = page.collections.length ? "" : topic ? `No collection has the topic “${topic}”.`
          : "No collections yet. Make one with New collection, /collections new <name>, or /library add <folder> --collection <name>.";
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
        }
      }
    }

    async function more(cursor) {
      const current = ++latest;
      try {
        const page = await call("collections", cursor, topic ?? undefined);
        if (current === latest) {
          cards.append(...page.collections.map(drawCollection));
          pager.update(page, false);
        }
      } catch (error) {
        if (current === latest) {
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
          await open(changed.id.slice(0, 8));
        }
        return changed;
      } catch (error) {
        message.textContent = error.message;
        return null;
      }
    }

    function drawMember(collection, { asset, path }) {
      const row = create("div", "asset-version");
      const kind = asset.kind === "structured" ? "Table" : "Document";
      const latestVersion = asset.versions.at(-1);
      const actions = create("span", "server-actions");
      if (asset.state === "trash") {
        actions.append(create("span", "model-detail", "In the trash"));
      } else {
        actions.append(button("Open", "text-button", () =>
          (asset.kind === "structured" ? onOpenTable : onOpenDocument)(latestVersion.reference)));
      }
      actions.append(button("Remove", "text-button", () =>
        change({ action: "remove", collection: collection.id.slice(0, 8), ids: [asset.id] })));
      row.append(
        create("span", "", asset.title),
        create("span", "model-detail", [kind, ...(latestVersion ? [`version ${latestVersion.number}`] : []), ...(path ? [path] : [])].join(" · ")),
        actions,
      );
      return row;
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
        create("div", "form-actions", button("Cancel", "secondary", () => form.remove()), save),
      );
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        save.disabled = true;
        change({
          action: "describe", collection: collection.id.slice(0, 8), name: name.value,
          description: description.value, topics: topicList(topics.value),
        }).finally(() => {
          save.disabled = false;
        });
      });
      return form;
    }

    // Shows one collection and its members, latest added first.
    async function open(wanted, cursor = null) {
      const current = ++latest;
      message.textContent = cursor ? "" : "Opening the collection…";
      try {
        const page = await call("collectionMembers", wanted, cursor);
        if (current !== latest) {
          return;
        }
        message.textContent = "";
        const { collection } = page;
        const rows = page.members.map((member) => drawMember(collection, member));
        if (cursor && shown === collection.id) {
          details.querySelector(".member-list").append(...rows);
        } else {
          shown = collection.id;
          const members = create("div", "member-list", ...rows);
          const back = button("← All collections", "text-button", () => load());
          filter.hidden = true;
          const edit = button("Edit description", "secondary", () => {
            details.querySelector("form")?.remove();
            details.querySelector(".collection-actions").after(editForm(collection));
            details.querySelector("form input").focus();
          });
          details.replaceChildren(
            create("div", "session-actions", back),
            create("h3", "", collection.name),
            create("p", collection.description ? "collection-description" : "model-detail",
              collection.description || "No description yet. Write one, or ask a chat model to propose one."),
            ...(collection.topics.length ? [create("p", "model-detail", topicChips(collection.topics))] : []),
            create("p", "model-detail", collectionLine(collection),
              ...(collection.description_document ? [" · ", button(`Description document, version ${collection.description_version}`, "text-button",
                () => onOpenDocument(collection.description_document))] : [])),
            create("div", "server-actions collection-actions", edit,
              button("Show in the library", "secondary", () => onShowLibrary(collection)),
              button("Show in the assets", "secondary", () => onShowAssets(collection))),
            members,
            ...(page.members.length ? [] : [create("p", "model-detail", "No documents or tables yet. Use Add to collection… on a card in the Library or the Assets, or /collections add.")]),
          );
          list.hidden = true;
          details.hidden = false;
          element.scrollTop = 0;
          back.focus();
        }
        details.querySelector(".members-more")?.remove();
        if (page.has_more) {
          details.append(button("Show more", "text-button members-more", () => open(wanted, page.next_cursor)));
        }
      } catch (error) {
        if (current === latest) {
          message.textContent = error.message;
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

    return { load: (wanted = null) => load(wanted), open };
  }

  return { createCollectionPanel, collectionChips, collectionLine, topicList };
})();

if (typeof module !== "undefined") {
  module.exports = { collectionLine, topicList };
}
