// What the views share, as the Library first did it: a detail page under one bar with the way back, rows with a
// picture, a title, one line and a menu, and the menu of a row.
//
// A view shows a detail with openDetail: its header, intro and list make room (the class detailing), and its way back
// is the same everywhere: ← in the bar, Escape, ⌘[ or Alt+←, and the back button of a mouse (app.js).
const { detailBar, openDetail, closeDetail, goBack, createRowMenu, listRow, labelPicture, createThumbnails, rowId,
  detailsBox, idValue, modelFacts } = (() => {
  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content.filter((part) => part !== null && part !== undefined && part !== false));
    return node;
  }

  function button(text, className, onClick) {
    const node = create("button", className, text);
    node.type = "button";
    node.addEventListener("click", onClick);
    return node;
  }

  // The bar of a detail: ←, the title with one quiet line below it, and what the detail can do, on the right.
  // label: where ← goes, such as "All jobs".
  function detailBar({ title, origin = "", label = "Back", back, tools = [] }) {
    const backButton = button("←", "detail-back", back);
    backButton.setAttribute("aria-label", label);
    backButton.title = label;
    const heading = create("h3", "", title);
    heading.title = title;
    const originLine = [origin].flat().filter(Boolean);
    const bar = create("div", "detail-bar", backButton,
      create("div", "detail-heading", heading, originLine.length ? create("p", "model-detail detail-origin", ...originLine) : null),
      ...tools);
    bar.back = backButton;
    return bar;
  }

  // view shows a detail; back is its way back to the list.
  function openDetail(view, back) {
    // A detail that is drawn again, such as a running job, keeps where it was scrolled to.
    if (!view.classList.contains("detailing")) {
      view.scrollTop = 0;
    }
    view.classList.add("detailing");
    view.goBack = back;
  }

  function closeDetail(view) {
    view.classList.remove("detailing");
    view.goBack = null;
  }

  // The way back of a view that shows a detail. False when it shows none.
  function goBack(view) {
    if (!view?.classList.contains("detailing") || typeof view.goBack !== "function") {
      return false;
    }
    view.goBack();
    return true;
  }

  // The menu of a row. It closes when you choose, click elsewhere, press Escape or scroll. items: { text, action,
  // danger } or "-" for a line between them.
  function createRowMenu(element) {
    const menu = create("div", "row-menu");
    menu.popover = "auto";
    menu.setAttribute("role", "menu");
    element.append(menu);
    const close = () => {
      if (menu.matches(":popover-open")) {
        menu.hidePopover();
      }
    };
    element.addEventListener("scroll", close);
    menu.addEventListener("keydown", (event) => {
      const items = [...menu.querySelectorAll("button")];
      const at = items.indexOf(document.activeElement);
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        items[(at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
      }
    });

    function open(anchor, items) {
      const nodes = items.map((item) => {
        if (item === "-") {
          return create("hr", "");
        }
        const node = button(item.text, `row-menu-item${item.danger ? " danger" : ""}`, () => {
          close();
          item.action();
        });
        node.setAttribute("role", "menuitem");
        return node;
      });
      menu.replaceChildren(...nodes);
      const box = anchor.getBoundingClientRect();
      menu.showPopover();
      const height = menu.offsetHeight;
      menu.style.left = `${Math.max(8, box.right - menu.offsetWidth)}px`;
      menu.style.top = `${box.bottom + 4 + height > window.innerHeight ? Math.max(8, box.top - height - 4) : box.bottom + 4}px`;
      menu.querySelector("button")?.focus();
    }

    return { open, close };
  }

  // One row of a list: a picture, the title, one quiet line, chips, and ⋯ with the menu. A click on the row, but not
  // on one of its buttons, opens it. Below the line, more such as a progress bar; below the row, row.extra shows
  // what the menu asks for, or a note such as why a file failed. Without onOpen the title is text; without a menu
  // there is no ⋯.
  function listRow({ picture, title, line, chips = [], onOpen = null, menu = null, menuLabel, below = [], note = null,
    className = "" }) {
    const row = create("article", `document-row ${className}`.trim());
    const titleNode = onOpen ? button(title, "document-title", onOpen) : create("span", "document-title", title);
    const more = menu ? button("⋯", "row-menu-button", () => menu(row, more)) : create("span", "");
    if (menu) {
      more.setAttribute("aria-label", menuLabel ?? `More for “${title}”`);
      more.setAttribute("aria-haspopup", "menu");
    }
    const extra = create("div", "document-extra", ...(note ? [note] : []));
    extra.hidden = !note;
    row.append(picture, create("div", "document-main", titleNode, create("div", "model-detail document-line", ...[line].flat()),
      ...below), create("div", "document-chips", ...chips), more, extra);
    row.extra = extra;
    if (onOpen) {
      row.classList.add("opens");
      row.addEventListener("click", (event) => {
        if (!event.target.closest("button, a, input, select, label, .document-extra")) {
          titleNode.click();
        }
      });
    }
    return row;
  }

  // The ID of a row, in its line: of a UUID the first 8 characters, which every command takes, with the whole ID to
  // point at. Another ID, such as a tool's name, as it is.
  function rowId(id) {
    const node = create("code", "row-id", /^[0-9a-f]{8}-[0-9a-f-]{27}$/i.test(String(id)) ? String(id).slice(0, 8) : String(id));
    node.title = String(id);
    return node;
  }

  // "Details" of a document, a table, a collection, a job, a service or a tool: folded below its bar, as a table of
  // names and values that uses little room, and only to read: no buttons. rows: [name, value] with text, a node or
  // a list of lines as the value; an empty value leaves its row out. box: an existing <details> to fill again.
  function detailsBox({ rows = [], open = false, box = null }) {
    const details = box ?? create("details", "detail-about");
    if (!box) {
      details.open = open;
    }
    const table = create("dl", "detail-table");
    for (const [name, value] of rows) {
      const lines = (Array.isArray(value) ? value : [value]).filter((line) => line !== null && line !== undefined && line !== "");
      if (!lines.length) {
        continue;
      }
      table.append(create("dt", "", name), create("dd", "",
        ...lines.flatMap((line, index) => (index ? [create("br", ""), line] : [line]))));
    }
    details.replaceChildren(create("summary", "", "Details"), table);
    return details;
  }

  // What a server says about a model, as short parts: "56.8B nvfp4 (MLX)", "context 1M", "temperature 1".
  function modelFacts({ parameters, quantization, runner, context, temperature } = {}) {
    // 1048576 is 1M and 32768 is 32K, but 128000 is 128K: as the model's makers count.
    const tokens = (count) => (count % (1024 * 1024) === 0 ? `${count / (1024 * 1024)}M`
      : count % 1000 === 0 ? `${count / 1000}K` : count % 1024 === 0 ? `${count / 1024}K` : count.toLocaleString("en-US"));
    const size = [parameters, quantization].filter(Boolean).join(" ");
    return [
      size && (runner ? `${size} (${runner.length <= 5 ? runner.toUpperCase() : runner})` : size),
      Number.isInteger(context) && `context ${tokens(context)}`,
      temperature !== undefined && temperature !== null && `temperature ${temperature}`,
    ].filter(Boolean);
  }

  // A UUID, whole, to read and select in Details.
  function idValue(id) {
    return create("code", "detail-id", String(id));
  }

  // A picture with a label instead of a page, such as ✓ or the share of a job that is done.
  function labelPicture(label, className = "") {
    const box = create("div", `document-thumb ${className}`.trim(), create("span", "", label));
    box.setAttribute("aria-hidden", "true");
    return box;
  }

  // The pictures of rows: the first page of a document, loaded once its row comes near the screen, else a label
  // such as PDF. They are kept by reference: a version never changes.
  function createThumbnails(element, call) {
    const thumbnails = new Map();
    const nearScreen = new IntersectionObserver((entries) => {
      for (const entry of entries.filter(({ isIntersecting }) => isIntersecting)) {
        nearScreen.unobserve(entry.target);
        entry.target.load();
      }
    }, { root: element, rootMargin: "400px 0px" });

    return function draw(version, label) {
      const box = create("div", "document-thumb", create("span", "", label));
      box.setAttribute("aria-hidden", "true");
      const show = (image) => {
        if (image) {
          const picture = create("img", "");
          picture.src = image;
          picture.alt = "";
          box.replaceChildren(picture);
          box.classList.add("has-page");
        }
      };
      if (!version) {
        return box;
      }
      if (thumbnails.has(version.reference)) {
        show(thumbnails.get(version.reference));
      } else if (version.pages) {
        box.load = () => call("thumbnail", version.reference).then(({ image }) => {
          thumbnails.set(version.reference, image);
          show(image);
        }).catch(() => {});
        nearScreen.observe(box);
      }
      return box;
    };
  }

  return { detailBar, openDetail, closeDetail, goBack, createRowMenu, listRow, labelPicture, createThumbnails, rowId,
    detailsBox, idValue, modelFacts };
})();

if (typeof module !== "undefined") {
  module.exports = { detailBar, openDetail, closeDetail, goBack, detailsBox, modelFacts };
}
