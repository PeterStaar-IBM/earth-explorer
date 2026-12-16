// The Models view: choose a model, and add, edit or remove servers.
function createModelPanel({ element, call, onUse, onChange }) {
  const list = element.querySelector("#model-list");
  const message = element.querySelector("#model-message");
  const file = element.querySelector("#model-file");
  const form = element.querySelector("#server-form");
  const formTitle = element.querySelector("#server-form-title");
  const formError = element.querySelector("#server-form-error");
  const removeKey = element.querySelector("#remove-key");
  const { name, url, model, api_key: apiKey, remove_key: removeKeyBox } = form.elements;

  let data = { servers: [], active: null };
  let editing = null;
  let latestLoad = 0;

  function create(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = text ?? "";
    return node;
  }

  function action(text, label, onClick) {
    const button = create("button", "secondary", text);
    button.type = "button";
    button.setAttribute("aria-label", label);
    button.addEventListener("click", onClick);
    return button;
  }

  function choice(title, value, ready) {
    const active = value === data.active;
    const button = create("button", "model-choice");
    button.type = "button";
    button.disabled = !ready;
    button.setAttribute("aria-pressed", String(active));
    button.append(create("span", "model-name", title), create("span", "model-use", active ? "In use" : "Use"));
    button.addEventListener("click", () => onUse(value));
    return button;
  }

  function card(server) {
    const section = create("section", "server");
    const header = create("header", "");
    const title = create("div", "server-title");
    title.append(create("h3", "", server.name));
    if (server.detected) {
      title.append(create("span", "badge", "Detected"));
    }
    title.append(create("span", `model-status${server.ready ? " ready" : ""}`, server.status));
    header.append(title);

    if (server.detected) {
      header.append(action("Customize", `Customize ${server.name}`, () => openForm(server)));
    } else {
      header.append(
        action("Edit", `Edit ${server.name}`, () => openForm(server)),
        action("Remove", `Remove ${server.name}`, () => remove(server))
      );
    }
    section.append(
      header,
      create("p", "model-detail", server.url),
      create("p", "model-detail", `API key: ${server.key}`)
    );
    for (const value of server.models) {
      section.append(choice(server.model ?? value.slice(server.name.length + 1), value, server.ready));
    }
    return section;
  }

  function render() {
    const none = create("section", "server");
    none.append(choice("No model: plain text searches for places", null, true));
    list.replaceChildren(none, ...data.servers.map(card));
    message.textContent = data.servers.length
      ? ""
      : "No models found. Start Ollama or LM Studio and refresh, or add a server.";
    file.textContent = data.file ? `Saved in ${data.file}` : "";
  }

  function show(result) {
    data = result;
    render();
    onChange(result);
  }

  async function load() {
    const current = ++latestLoad;
    message.textContent = "Looking for models…";
    try {
      const result = await call("models");
      if (current === latestLoad) {
        show(result);
      }
      return result;
    } catch (error) {
      if (current === latestLoad) {
        data = { servers: [], active: null };
        list.replaceChildren();
        message.textContent = error.message;
      }
      throw error;
    }
  }

  function closeForm() {
    form.hidden = true;
    editing = null;
    form.reset();
  }

  // Editing starts from a saved server. A detected server is saved as a new one.
  function openForm(server) {
    form.reset();
    formError.textContent = "";
    editing = server && !server.detected ? server : null;
    formTitle.textContent = editing ? `Edit ${server.name}` : "Add a server";
    name.value = server?.name ?? "";
    url.value = server?.url ?? "";
    model.value = server?.model ?? "";
    const hasSavedKey = Boolean(editing) && editing.key !== "none" && !editing.key_variable;
    apiKey.value = editing?.key_variable ? `\${${editing.key_variable}}` : "";
    apiKey.placeholder = hasSavedKey ? `Saved (${editing.key}). Leave empty to keep it.` : "Optional";
    removeKey.hidden = !hasSavedKey;
    form.hidden = false;
    form.scrollIntoView({ block: "nearest" });
    name.focus();
  }

  async function remove(server) {
    if (!window.confirm(`Remove ${server.name} from your models?`)) {
      return;
    }
    const current = ++latestLoad;
    try {
      const result = await call("removeServer", server.name);
      if (current === latestLoad) {
        closeForm();
        show(result);
      }
    } catch (error) {
      message.textContent = error.message;
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const server = { name: name.value, url: url.value, model: model.value };
    const key = apiKey.value.trim();
    const hadVariable = Boolean(editing?.key_variable);
    // Without api_key, the backend keeps the saved key, which this page never receives.
    if (key || hadVariable || removeKeyBox.checked) {
      server.api_key = key;
    }
    const current = ++latestLoad;
    const submit = form.querySelector("[type=submit]");
    submit.disabled = true;
    formError.textContent = "";
    try {
      const result = await call("saveServer", editing?.name ?? null, server);
      closeForm();
      if (current === latestLoad) {
        show(result);
      }
    } catch (error) {
      formError.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });

  element.querySelector("#add-server").addEventListener("click", () => openForm(null));
  element.querySelector("#refresh-models").addEventListener("click", () => load().catch(() => {}));
  element.querySelector("#cancel-server").addEventListener("click", closeForm);

  return {
    load,
    setActive(value) {
      data.active = value;
      render();
    },
  };
}
