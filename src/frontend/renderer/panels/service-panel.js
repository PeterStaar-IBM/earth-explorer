// The Services and Tools views: what the app can use, with a switch for each.
const { createServicePanel, createToolPanel } = (() => {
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

  // Loads a list, draws it, and saves changes. The calls return the whole list.
  function createPanel({ element, call, method, waiting, key, draw }) {
    const list = element.querySelector(".card-list");
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    let latest = 0;

    async function update(name, ...args) {
      const current = ++latest;
      list.inert = true;
      message.textContent = waiting;
      try {
        const data = await call(name, ...args);
        if (current === latest) {
          list.replaceChildren(...data[key].map((item) => draw(item, update)));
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
        }
      }
    }

    return { load: () => update(method) };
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

  function drawService(service, update) {
    const card = create("section", "server");
    const header = create("header", "server-title");
    header.append(
      create("h3", "", service.name),
      create("span", `model-status${service.ready ? " ready" : ""}${service.enabled ? "" : " off"}`, service.status)
    );
    const actions = create("span", "server-actions");
    header.append(actions);
    const address = create("p", "model-detail", service.url);
    card.append(header, create("p", "", service.purpose), address);
    // Docling in the app: the vision-language models that --model can use here, and MLX.
    if (service.presets) {
      card.append(create("p", "model-detail", modelsLine(service.presets)));
    }
    if (service.mlx) {
      card.append(create("p", "model-detail", service.mlx));
    }
    if (service.fixed) {
      actions.append(create("span", "model-detail", "Always on"));
      return card;
    }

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
        edit.hidden = false;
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
      edit.hidden = true;
      input.focus();
    });
    if (service.key !== undefined) {
      card.append(drawKey(service, update));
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
      card.append(warning);
    }
    edit.hidden = Boolean(service.any_site || service.in_app);
    actions.append(edit, createSwitch(`Use ${service.name}`, service.enabled, (enabled) =>
      update("saveService", service.id, { enabled })));
    return card;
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

  function drawTool(tool, update) {
    const card = create("section", "server");
    const header = create("header", "server-title");
    header.append(create("h3", "", tool.title), create("code", "model-detail", tool.name));
    const actions = create("span", "server-actions");
    actions.append(createSwitch(`Use ${tool.title}`, tool.enabled, (enabled) =>
      update("saveTool", tool.name, enabled)));
    header.append(actions);
    const details = [];
    if (tool.inputs.length) {
      details.push(`Inputs: ${tool.inputs.join(", ")}`);
    }
    if (tool.services.length) {
      details.push(`Uses: ${tool.services.join(", ")}`);
    }
    card.append(header, create("p", "", tool.summary));
    if (details.length) {
      card.append(create("p", "model-detail", details.join(" · ")));
    }
    if (tool.enabled && tool.missing.length) {
      card.append(create("p", "form-error", `Not available: turn on ${tool.missing.join(" and ")} in /services.`));
    }
    return card;
  }

  return {
    createServicePanel: ({ element, call }) => createPanel({
      element, call, method: "services", waiting: "Checking the services…", key: "services", draw: drawService,
    }),
    createToolPanel: ({ element, call }) => createPanel({
      element, call, method: "tools", waiting: "", key: "tools", draw: drawTool,
    }),
  };
})();
