// The Services and Tools views: what the app can use, with a switch for each.
const { createServicePanel, createToolPanel, inGroups, settingsScreen } = (() => {
  function create(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = text ?? "";
    return node;
  }

  function createSwitch(label, checked, onChange) {
    const node = create("label", "switch");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.setAttribute("role", "switch");
    input.setAttribute("aria-label", label);
    input.checked = checked;
    input.addEventListener("change", () => onChange(input.checked));
    node.append(input, checked ? "On" : "Off");
    return node;
  }

  // Loads a list, draws it as rows of the Library, and saves changes. The calls return the whole list. A row opens
  // a page of its own (detail-view.js): its bar with the switch, then what draw shows of it.
  function createPanel({ element, call, method, waiting, key, idOf, row, draw, title, label, arrange, context = () => [], onLoaded = () => {} }) {
    const list = element.querySelector(".card-list");
    list.classList.add("document-rows");
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    const details = document.createElement("div");
    details.className = "row-details";
    details.hidden = true;
    list.after(details);
    let latest = 0;
    let items = [];
    // The id of the open item, if one is open.
    let opened = null;

    function close() {
      opened = null;
      details.hidden = true;
      details.replaceChildren();
      list.hidden = false;
      file.hidden = false;
      closeDetail(element);
    }

    function open(id) {
      const item = items.find((each) => idOf(each) === id);
      if (!item) {
        close();
        return;
      }
      const first = opened !== id;
      opened = id;
      const shown = row(item, update);
      const bar = detailBar({ title: title(item), origin: shown.line, label, back: () => {
        close();
        list.querySelector(".document-title")?.focus();
      }, tools: shown.tools });
      details.replaceChildren(bar, ...draw(item, update));
      list.hidden = true;
      file.hidden = true;
      details.hidden = false;
      openDetail(element, () => bar.back.click());
      if (first) {
        bar.back.focus();
      }
    }

    function drawRow(item) {
      const shown = row(item, update);
      return listRow({
        picture: shown.picture, title: title(item), line: [rowId(idOf(item)), " · ", shown.line],
        chips: shown.tools, onOpen: () => open(idOf(item)), note: shown.note,
      });
    }

    async function update(name, ...args) {
      const current = ++latest;
      list.inert = true;
      details.inert = true;
      message.textContent = waiting;
      try {
        const data = await call(name, ...args, ...context());
        if (current === latest) {
          items = data[key];
          onLoaded(data);
          list.replaceChildren(...(arrange ? arrange(data, drawRow) : items.map(drawRow)));
          if (opened) {
            open(opened);
          }
          message.textContent = "";
          file.textContent = `Changes are saved in ${data.file}`;
        }
      } catch (error) {
        if (current === latest) {
          // Draw the saved state again, because a switch may show a change that failed.
          if (name !== method) {
            await update(method);
          }
          message.textContent = error.message;
        }
      } finally {
        if (current === latest || name !== method) {
          list.inert = false;
          details.inert = false;
        }
      }
    }

    return {
      load: () => {
        close();
        return update(method);
      },
      // For the chat (screen-context.js): the list, or the page of one service or tool by its public ID.
      screen: () => settingsScreen(opened),
    };
  }

  // The list, or the item whose page is open: its ID only, never its address, key or a form value.
  function settingsScreen(opened) {
    return opened ? { mode: "detail", status: "ready", name: String(opened) } : { mode: "list", status: "ready" };
  }

  // The presets of /library add --model that can run on this computer, with their engine.
  function modelsLine(presets) {
    if (!presets.length) {
      return "Models for --model: none downloaded. Run npm run setup -- --vlm to download granite_docling_v2_500m.";
    }
    const named = presets.map(({ preset, engine, install }) =>
      `${preset} (${engine === "mlx" ? "MLX" : "transformers"}${install ? ", installed by the first job" : ""})`);
    return `Models for --model: ${named.join(", ")}`;
  }

  // A row of a service: on, off or always on as its picture, what it is for and its state, and its switch.
  function serviceRow(service, update) {
    const tools = service.fixed ? [create("span", "model-detail", "Always on")]
      : [createSwitch(`Use ${service.name}`, service.enabled, (enabled) => update("saveService", service.id, { enabled }))];
    return {
      picture: labelPicture(service.fixed || service.enabled ? (service.ready ? "✓" : "!") : "OFF",
        `job-mark ${!service.fixed && !service.enabled ? "off" : service.ready ? "done" : "failed"}`),
      line: [service.status, service.purpose].filter(Boolean).join(" · "),
      tools,
    };
  }

  // The page of a service: what it is for, its address with Change URL, its key, where files go, and Docling's models.
  function drawService(service, update) {
    // What it is for is in the bar, below its name.
    const parts = [];
    const address = create("p", "model-detail", service.url);
    const edit = create("button", "text-button", "Change URL");
    edit.type = "button";
    edit.setAttribute("aria-label", `Change the URL of ${service.name}`);
    edit.addEventListener("click", () => {
      const form = create("form", "url-form");
      const input = document.createElement("input");
      input.type = "text";
      input.value = service.url;
      input.required = true;
      input.setAttribute("aria-label", `URL of ${service.name}`);
      const save = create("button", "", "Save");
      save.type = "submit";
      const cancel = create("button", "secondary", "Cancel");
      cancel.type = "button";
      const close = () => {
        form.replaceWith(address);
        edit.focus();
      };
      cancel.addEventListener("click", close);
      form.append(input, cancel, save);
      if (service.custom) {
        const reset = create("button", "secondary", "Use default");
        reset.type = "button";
        reset.addEventListener("click", () => update("saveService", service.id, { url: "" }));
        cancel.before(reset);
      }
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        update("saveService", service.id, { url: input.value });
      });
      address.replaceWith(form);
      input.focus();
    });
    if (!service.fixed && !service.any_site && !service.in_app) {
      address.append(" ", edit);
    }
    // Docling in the app has no address.
    if (!service.in_app) {
      parts.push(address);
    }
    if (service.key !== undefined) {
      parts.push(drawKey(service, update));
    }
    // A Docling Serve that is not on this computer gets files only after you approve its address, once.
    if (service.sent_to) {
      const warning = create("p", "model-detail", `Files are sent to this server: ${service.sent_to}.`);
      if (service.approve) {
        const approve = create("button", "text-button", "Approve this server");
        approve.type = "button";
        approve.addEventListener("click", () => update("saveService", service.id, { approve: service.approve }));
        warning.append(" ", approve);
      }
      parts.push(warning);
    }
    // Docling in the app: the vision-language models that --model can use here, and MLX.
    if (service.presets) {
      parts.push(create("p", "model-detail", modelsLine(service.presets)));
    }
    if (service.mlx) {
      parts.push(create("p", "model-detail", service.mlx));
    }
    return [...parts, detailsBox({ rows: [
      ["ID", idValue(service.id)],
      ["State", service.status],
      ["Address", service.in_app ? "in the app" : service.url],
      ["API key", service.key],
      ["Files go to", service.sent_to],
    ] })];
  }

  // An API key, such as for Brave Search. It is never shown: only where it comes from.
  function drawKey(service, update) {
    const line = create("p", "model-detail", `API key: ${service.key}`);
    const change = create("button", "text-button", service.key === "none" ? "Add key" : "Change key");
    change.type = "button";
    change.addEventListener("click", () => {
      const form = create("form", "url-form");
      const input = document.createElement("input");
      input.type = "password";
      input.autocomplete = "off";
      input.placeholder = "Key, or ${VARIABLE}";
      input.setAttribute("aria-label", `API key of ${service.name}`);
      const save = create("button", "", "Save");
      save.type = "submit";
      const cancel = create("button", "secondary", "Cancel");
      cancel.type = "button";
      cancel.addEventListener("click", () => form.replaceWith(line));
      form.append(input, cancel, save);
      if (service.key !== "none" && !service.key.startsWith("$EARTH")) {
        const remove = create("button", "secondary", "Remove");
        remove.type = "button";
        remove.addEventListener("click", () => update("saveService", service.id, { key: "" }));
        cancel.before(remove);
      }
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        update("saveService", service.id, { key: input.value });
      });
      line.replaceWith(form);
      input.focus();
    });
    line.append(" ", change);
    return line;
  }

  function groupTitle(text) {
    const title = create("div", "row-group-title");
    title.append(create("h3", "", text));
    return title;
  }

  // The rows of the tools below the names of their groups. A tool of two groups has a row in both, with one switch.
  function inGroups({ groups, tools }, drawRow) {
    const byName = new Map(tools.map((tool) => [tool.name, tool]));
    return groups.flatMap((group) => [
      groupTitle(group.title),
      ...group.tools.filter((name) => byName.has(name)).map((name) => drawRow(byName.get(name))),
    ]);
  }

  // On and not usable for the agent is not a mistake, as a missing service is: it is quiet.
  function toolNote(tool) {
    return create("p", tool.missing.length ? "form-error" : "model-detail", `Not available: ${tool.reason}`);
  }

  // A row of a tool: on or off as its picture, what it does, and its switch. Below it, why it can't run.
  function toolRow(tool, update) {
    const missing = tool.enabled && tool.reason;
    return {
      picture: labelPicture(tool.enabled ? (tool.missing.length ? "!" : missing ? "–" : "✓") : "OFF",
        `job-mark ${tool.enabled ? (tool.missing.length ? "failed" : missing ? "off" : "done") : "off"}`),
      line: tool.summary,
      tools: [createSwitch(`Use ${tool.title}`, tool.enabled, (enabled) => update("saveTool", tool.name, enabled))],
      note: missing ? toolNote(tool) : null,
    };
  }

  // The page of a tool: what it does (in its bar), why it can't run, and in Details its inputs and the services it uses.
  function drawTool(tool) {
    const parts = [];
    if (tool.enabled && tool.reason) {
      parts.push(toolNote(tool));
    }
    return [...parts, detailsBox({ open: true, rows: [
      ["Name", idValue(tool.name)],
      ["State", tool.enabled ? "on" : "off"],
      ["Groups", tool.groups.join(", ")],
      ["Effect", tool.effect],
      ["Inputs", tool.inputs.join(", ") || "none"],
      ...tool.withheld.map(({ input, about }) => ["Not allowed", `${input}: ${about}`]),
      ["Uses", tool.services.join(", ") || "no online service"],
    ] })];
  }

  return {
    createServicePanel: ({ element, call }) => createPanel({
      element, call, method: "services", waiting: "Checking the services…", key: "services", draw: drawService,
      idOf: (service) => service.id, title: (service) => service.name, label: "All services",
      row: serviceRow,
    }),
    // context: the agent of the session and the model of the chat, whose tools these are.
    createToolPanel: ({ element, call, context, onChange }) => createPanel({
      element, call, method: "tools", waiting: "", key: "tools", draw: drawTool,
      idOf: (tool) => tool.name, title: (tool) => tool.title, label: "All tools",
      row: toolRow, arrange: inGroups, context,
      onLoaded: ({ agent }) => {
        const who = agent ? `What ${agent.title} can do, the agent of this session.` : "What a chat model can do.";
        element.querySelector(".page-intro").textContent = `${who} The switches are for all agents.`;
        onChange?.();
      },
    }),
    inGroups,
    settingsScreen,
  };
})();

if (typeof module !== "undefined") {
  module.exports = { inGroups, settingsScreen };
}
