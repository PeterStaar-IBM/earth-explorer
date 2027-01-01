// The Models view: choose a model and its thinking level, and manage the servers.
function createModelPanel({ element, call, onUse, onChange }) {
  const list = element.querySelector("#model-list");
  const message = element.querySelector("#model-message");
  const file = element.querySelector("#model-file");
  const tasks = element.querySelector("#model-tasks");
  const form = element.querySelector("#server-form");
  const formTitle = element.querySelector("#server-form-title");
  const formError = element.querySelector("#server-form-error");
  const removeKey = element.querySelector("#remove-key");
  const { name, url, model, api_key: apiKey, parallel, contextWindow, maxTokens, maxTokensField, remove_key: removeKeyBox } = form.elements;

  const LEVEL_NAMES = { xhigh: "very high", max: "maximum" };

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
    const button = create("button", "text-button", text);
    button.type = "button";
    button.setAttribute("aria-label", label);
    button.addEventListener("click", onClick);
    return button;
  }

  // The order on screen, which gives the numbers for /model <number>.
  function choices() {
    return data.servers.flatMap((server) => server.models.map((item) => ({ ...item, server })));
  }

  function levelName(level) {
    return LEVEL_NAMES[level] ?? level;
  }

  function thinkingSelect(item) {
    const { options, default: standard, level } = item.thinking;
    const label = create("label", "thinking", "Thinking");
    const select = create("select", "");
    select.setAttribute("aria-label", `Thinking level for ${item.name}`);
    // Keep showing a level from the file that the model doesn't list.
    const levels = level && !options.includes(level) ? [...options, level] : options;
    select.append(
      new Option(standard ? `default (${levelName(standard)})` : "default", ""),
      ...levels.map((value) => new Option(levelName(value), value))
    );
    select.value = level ?? "";
    select.addEventListener("change", async () => {
      select.disabled = true;
      try {
        await call("setThinking", item.name, select.value || null);
        const target = data.servers.flatMap(({ models }) => models).find(({ name: other }) => other === item.name);
        if (target?.thinking) {
          target.thinking.level = select.value || null;
        }
        message.textContent = "";
        onChange(data);
      } catch (error) {
        select.value = level ?? "";
        message.textContent = error.message;
      } finally {
        select.disabled = false;
      }
    });
    label.append(select);
    return label;
  }

  // One model, as a row of the Library: its number for /model <number> as its picture, its name, one line with
  // what it can do and what the server says about it (size, context), and its thinking level. A click uses it; one that is in use says so.
  function row(number, item) {
    const active = item.name === data.active;
    const modes = item.modes.filter((mode) => mode !== "Thinking");
    const line = [active ? "In use" : null, !item.chat ? "Can't chat" : !item.known ? "Modes not reported by the server" : null,
      ...modes, ...modelFacts(item.facts), ...limitParts(item.limits), !item.ready ? "not ready" : null].filter(Boolean).join(" · ") || "Chat";
    const node = listRow({
      picture: labelPicture(String(number), `model-number${active ? " active" : ""}`),
      title: item.id,
      line,
      chips: [item.thinking ? thinkingSelect(item) : null,
        item.chat ? action("Limits", `Limits of ${item.name}`, () => showLimits(node, item)) : null].filter(Boolean),
      onOpen: item.ready && !active ? () => onUse(item.name) : null,
      className: `model-row${active ? " active" : ""}`,
    });
    node.setAttribute("aria-current", String(active));
    return node;
  }

  // The limits of one model, below its row. An empty field is the one of the server.
  function showLimits(node, item) {
    if (!node.extra.hidden) {
      node.extra.hidden = true;
      return;
    }
    const { own, loadedNote } = item.limits;
    const box = create("form", "server-form");
    const field = (key, text, standard) => {
      const input = document.createElement("input");
      Object.assign(input, { name: key, type: "number", min: 1, step: 1, value: own[key] ?? "", placeholder: standard ? `${standard} (of the server)` : "not known" });
      const label = create("label", "", text);
      label.append(input);
      return label;
    };
    const error = create("p", "form-error");
    error.setAttribute("role", "alert");
    const save = create("button", "", "Save");
    save.type = "submit";
    const actions = create("div", "form-actions");
    actions.append(save);
    box.append(...(loadedNote ? [create("p", "model-detail", loadedNote)] : []),
      field("contextWindow", "Context: the most tokens of a question with its answer", item.server.contextWindow),
      field("maxTokens", "Most tokens of one answer", item.server.maxTokens), error, actions);
    box.addEventListener("submit", async (event) => {
      event.preventDefault();
      error.textContent = "";
      try {
        await update("setLimits", item.name, Object.fromEntries(["contextWindow", "maxTokens"].map((key) =>
          [key, box.elements[key].value ? Number(box.elements[key].value) : null])));
      } catch (problem) {
        error.textContent = problem.message;
      }
    });
    node.extra.replaceChildren(box);
    node.extra.hidden = false;
    box.elements.contextWindow.focus();
  }

  // A heading for each server: its name, its state, its address and key, and Edit, Remove or Customize.
  function card(server, rows) {
    const header = create("header", "row-group");
    const title = create("div", "row-group-title");
    title.append(create("h3", "", server.name),
      create("span", `model-status${server.ready ? " ready" : ""}`, server.status));
    const actions = create("span", "server-actions");
    if (server.detected) {
      actions.append(action("Customize", `Customize ${server.name}`, () => openForm(server)));
    } else {
      actions.append(
        action("Edit", `Edit ${server.name}`, () => openForm(server)),
        action("Remove", `Remove ${server.name}`, () => remove(server))
      );
    }
    title.append(actions);
    header.append(title, create("p", "model-detail",
      [server.detected ? "Detected on this computer" : null, server.url, `API key: ${server.key}`].filter(Boolean).join(" · ")));
    const models = create("div", "card-list document-rows");
    models.append(...rows);
    const section = create("section", "row-section");
    section.append(header, models);
    return section;
  }

  // One task, with the model that it uses. A chosen model that is gone stays in the list, and the line says so.
  function taskRow(item) {
    const select = create("select", "");
    select.setAttribute("aria-label", `Model for ${item.title}`);
    const ready = choices().filter((each) => each.ready).map((each) => each.name);
    const first = item.task === "default" ? new Option("the chat's model", "") : new Option("as all tasks", "");
    const chat = item.task === "default" ? [] : [new Option("the chat's model", "chat")];
    const kept = item.model && item.model !== "chat" && !ready.includes(item.model) ? [item.model] : [];
    select.append(first, ...chat, ...[...ready, ...kept].map((value) => new Option(value, value)));
    select.value = item.model === "chat" && item.task === "default" ? "" : item.model ?? "";
    select.addEventListener("change", async () => {
      select.disabled = true;
      try {
        await update("setTask", item.task, item.role, select.value || null);
      } catch (error) {
        render();
        message.textContent = error.message;
      }
    });
    const label = create("label", "thinking");
    label.append(select);
    const thinking = item.thinking ? `Thinking: ${levelName(item.thinking)}. ` : "";
    return listRow({
      picture: labelPicture(item.missing ? "!" : "✓", `job-mark ${item.missing ? "failed" : "done"}`),
      title: item.title, line: `${thinking}${item.about}`, chips: [label],
      note: item.missing ? create("p", "form-error", item.model
        ? `${item.model} is not available. Choose another model.` : "Not available.") : null,
    });
  }

  function renderTasks() {
    const found = data.tasks ?? [];
    tasks.hidden = !found.length;
    const header = create("header", "row-group");
    header.append(create("h3", "", "Tasks"),
      create("p", "model-detail", "Work that the app asks a model for by itself. It uses the chat's model, unless you choose another."));
    const rows = create("div", "card-list document-rows");
    rows.append(...found.map(taskRow));
    tasks.replaceChildren(header, rows);
  }

  function render() {
    renderTasks();
    let number = 0;
    list.replaceChildren(...data.servers.map((server) =>
      card(server, server.models.map((item) => row((number += 1), { ...item, server })))));
    message.textContent = data.servers.length
      ? (data.active ? "" : "No model in use. Plain text searches for places.")
      : "No models found. Start Ollama or LM Studio, or add a server.";
    file.textContent = data.file ? `Saved in ${data.file}` : "";
  }

  // Runs a call that returns the list of servers, and displays the result.
  async function update(method, ...args) {
    const current = ++latestLoad;
    const result = await call(method, ...args);
    if (current === latestLoad) {
      data = result;
      render();
      onChange(result);
    }
    return result;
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
    parallel.value = server?.parallel ?? "";
    contextWindow.value = server?.contextWindow ?? "";
    maxTokens.value = server?.maxTokens ?? "";
    maxTokensField.value = server?.maxTokensField ?? "";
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
    try {
      await update("removeServer", server.name);
      closeForm();
    } catch (error) {
      message.textContent = error.message;
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const server = { name: name.value, url: url.value, model: model.value,
      parallel: parallel.value ? Number(parallel.value) : null,
      contextWindow: contextWindow.value ? Number(contextWindow.value) : null,
      maxTokens: maxTokens.value ? Number(maxTokens.value) : null, maxTokensField: maxTokensField.value || null };
    const key = apiKey.value.trim();
    const hadVariable = Boolean(editing?.key_variable);
    // Without api_key, the backend keeps the saved key, which this page never receives.
    if (key || hadVariable || removeKeyBox.checked) {
      server.api_key = key;
    }
    const submit = form.querySelector("[type=submit]");
    submit.disabled = true;
    formError.textContent = "";
    try {
      await update("saveServer", editing?.name ?? null, server);
      closeForm();
    } catch (error) {
      formError.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });

  element.querySelector("#add-server").addEventListener("click", () => openForm(null));

  return {
    choices,
    async load() {
      message.textContent = "Looking for models…";
      try {
        return await update("models");
      } catch (error) {
        data = { servers: [], active: null };
        renderTasks();
        list.replaceChildren();
        file.textContent = "";
        message.textContent = error.message;
        throw error;
      }
    },
    setActive(value) {
      data.active = value;
      render();
    },
    // For the chat (screen-context.js): the list, or the saved server whose form is open.
    screen: () => modelScreen(editing),
  };
}

// The limits that count, as short parts, and where the context comes from. The longest context that a model can have is not
// one of them: that is in modelFacts. Nothing is said of what nobody set or measured.
function limitParts({ configured, loaded, output } = {}) {
  const number = (value) => value.toLocaleString("en-US");
  return [loaded && `loaded with ${number(loaded)} tokens`, configured && `limit ${number(configured)} tokens`,
    output && `writes at most ${number(output)}`].filter(Boolean);
}

// The list, or the saved server being edited, by its name only: never its address, key or what the form holds now.
// A new server that is not saved yet is not named.
function modelScreen(editing) {
  return editing?.name ? { mode: "detail", status: "ready", name: String(editing.name) } : { mode: "list", status: "ready" };
}

if (typeof module !== "undefined") {
  module.exports = { modelScreen, limitParts };
}
