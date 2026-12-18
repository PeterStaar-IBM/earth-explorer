// The session's name above the chat, with a menu to switch to another session.
function createSessionMenu({ element, call, getActive, getOpen, onOpen, onNew, onAll }) {
  const MAX_ITEMS = 12;
  const toggle = element.querySelector("#session-toggle");
  const name = element.querySelector("#session-name");
  const badge = element.querySelector("#session-badge");
  const menu = element.querySelector("#session-menu");
  const list = menu.querySelector(".session-items");
  const message = menu.querySelector(".session-message");
  let latest = 0;
  let saved = [];

  function formatAge(time) {
    const minutes = Math.round((Date.now() - time) / 60_000);
    if (minutes < 1) {
      return "now";
    }
    if (minutes < 60) {
      return `${minutes} min`;
    }
    if (minutes < 24 * 60) {
      return `${Math.round(minutes / 60)} h`;
    }
    return new Date(time).toLocaleDateString([], { day: "numeric", month: "short" });
  }

  // The open sessions and the saved ones, latest first.
  function items() {
    const open = getOpen().filter(({ started }) => started);
    const ids = new Set(open.map(({ id }) => id));
    return [
      ...open.map((session) => ({ id: session.id, title: session.title, updated: session.updated, session })),
      ...saved.map(({ id, file, summary, updated }) => ({ id: id ?? file, file, title: summary, updated: Date.parse(updated) }))
        .filter(({ id }) => !ids.has(id)),
    ].sort((a, b) => b.updated - a.updated);
  }

  function drawItem(item) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "session-item";
    const current = item.id === getActive().id;
    if (current) {
      button.setAttribute("aria-current", "true");
    }
    const title = document.createElement("span");
    title.className = "session-title";
    title.textContent = item.title ?? "Untitled session";
    const state = document.createElement("span");
    state.className = "session-state";
    if (item.session?.answering) {
      state.textContent = "Answering…";
      state.classList.add("busy");
    } else if (item.session?.unread) {
      state.textContent = "New answer";
      state.classList.add("unread");
    } else {
      state.textContent = formatAge(item.updated);
    }
    button.append(title, state);
    button.addEventListener("click", () => {
      close();
      if (!current) {
        onOpen(item);
      }
    });
    return button;
  }

  function drawList() {
    const focused = [...list.children].indexOf(document.activeElement);
    const buttons = items().slice(0, MAX_ITEMS).map(drawItem);
    list.replaceChildren(...buttons);
    buttons[focused]?.focus();
    message.textContent = buttons.length ? "" : "No other sessions yet.";
  }

  async function refresh() {
    const current = ++latest;
    const { sessions } = await call("sessions");
    if (current === latest) {
      saved = sessions;
    }
  }

  async function open() {
    menu.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    drawList();
    try {
      await refresh();
      if (!menu.hidden) {
        drawList();
        list.querySelector("button")?.focus();
      }
    } catch (error) {
      message.textContent = error.message;
    }
  }

  function close() {
    menu.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
  }

  toggle.addEventListener("click", () => (menu.hidden ? open() : close()));
  element.querySelector("#new-session").addEventListener("click", () => {
    close();
    onNew();
  });
  menu.querySelector("#all-sessions").addEventListener("click", () => {
    close();
    onAll();
  });
  element.addEventListener("focusout", ({ relatedTarget }) => {
    if (relatedTarget && !element.contains(relatedTarget)) {
      close();
    }
  });
  document.addEventListener("pointerdown", ({ target }) => {
    if (!element.contains(target)) {
      close();
    }
  });
  element.addEventListener("keydown", (event) => {
    if (menu.hidden) {
      return;
    }
    if (event.key === "Escape") {
      close();
      toggle.focus();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const buttons = [...menu.querySelectorAll("button")];
      const step = event.key === "ArrowDown" ? 1 : -1;
      buttons[(buttons.indexOf(document.activeElement) + step + buttons.length) % buttons.length].focus();
    }
  });

  return {
    open,
    // Finds a session by part of its name, the latest first.
    async find(text) {
      await refresh();
      const wanted = text.toLowerCase();
      return items().find(({ id, title }) => id !== getActive().id && title?.toLowerCase().includes(wanted));
    },
    update() {
      name.textContent = getActive().title ?? "New session";
      const others = getOpen().filter((session) => session !== getActive());
      const unread = others.filter((session) => session.unread).length;
      const busy = others.filter(({ answering }) => answering).length;
      badge.textContent = [unread && `${unread} new`, busy && `${busy} answering`].filter(Boolean).join(" · ");
      badge.classList.toggle("unread", unread > 0);
      badge.hidden = !unread && !busy;
      if (!menu.hidden) {
        drawList();
      }
    },
  };
}
